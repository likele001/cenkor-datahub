"""应用市场（hub 连接）API：拉取 Cenkor hub 的 cenkor-datahub 目录，一键下载/安装/升级扩展。

hub 协议（全部挂在 /api/v1/store 前缀）：
- 目录：GET  apps?product=cenkor-datahub（公开）
- 免费包：GET  cloud/public/packages/{app_key}?product=cenkor-datahub（需定价行 model=free）
- 付费包：GET  cloud/packages/{app_key}?license_key=...（需有效授权码）
- 设备码绑定：POST public/cloud/device/start → 门户确认 → POST public/cloud/device/poll 换发 instance_token
- 解绑：POST cloud/instance/revoke-self（Bearer instance_token）
"""
from __future__ import annotations

import hashlib
import logging
import re
import uuid
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import settings
from app.core.audit import write_audit
from app.core.deps import CurrentUser, get_db, require_permission
from app.core.errors import ApiError
from app.core.response import ok
from app.extension import licensing
from app.extension.loader import manager
from app.extension.manifest import parse_semver
from app.models.rbac import AppSetting

logger = logging.getLogger("datahub.market")

router = APIRouter(prefix="/market", tags=["market"])
_ADMIN = require_permission("datahub:extension:admin")

PRODUCT = "cenkor-datahub"
HUB_URL_KEY = "market.hub_url"
INSTANCE_UID_KEY = "market.instance_uid"
INSTANCE_TOKEN_KEY = "market.instance_token"
ACCOUNT_KEY = "market.account"
DEVICE_CODE_KEY = "market.bind_device_code"

APP_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


class HubIn(BaseModel):
    hub_url: str = Field(min_length=1, max_length=512)


class InstallIn(BaseModel):
    app_key: str = Field(min_length=1, max_length=64, pattern=APP_KEY_RE.pattern)
    license_key: str | None = Field(default=None, max_length=128)
    enable: bool = True


# ── 配置读写 ─────────────────────────────────────────────────────────────────

def _get(db: Session, key: str, default: str = "") -> str:
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    if row is None:
        return default
    val = (row.value_json or {}).get("value", default)
    return str(val) if val is not None else default


def _set(db: Session, key: str, value: str, uid: int | None = None) -> None:
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    if row is None:
        db.add(AppSetting(key=key, value_json={"value": value}, remark="market", updated_by=uid))
    else:
        row.value_json = {"value": value}
        row.updated_by = uid
    db.commit()


def _clear(db: Session, key: str) -> None:
    row = db.query(AppSetting).filter(AppSetting.key == key).first()
    if row is not None:
        db.delete(row)
        db.commit()


def _allowed_hosts() -> list[str]:
    raw = (settings.MARKET_HUB_ALLOWED_HOSTS or "").strip()
    return [h.strip().lower().lstrip(".") for h in raw.split(",") if h.strip()]


def _host_allowed(host: str) -> bool:
    allowed = _allowed_hosts()
    if not allowed or "*" in allowed:
        return True
    host = host.lower()
    return any(host == d or host.endswith("." + d) for d in allowed)


def _assert_url_allowed(url: str, label: str = "hub 地址") -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise ApiError(400, "VALIDATION_FAILED", f"{label}协议须为 http/https，收到「{parts.scheme or '空'}」")
    if not parts.hostname:
        raise ApiError(400, "VALIDATION_FAILED", f"{label}缺少主机名")
    if parts.username or parts.password:
        raise ApiError(400, "VALIDATION_FAILED", f"{label}不允许携带用户名/密码")
    if parts.query or parts.fragment:
        raise ApiError(400, "VALIDATION_FAILED", f"{label}不允许携带查询参数或锚点")
    if not _host_allowed(parts.hostname):
        raise ApiError(
            400,
            "VALIDATION_FAILED",
            f"{label}主机「{parts.hostname}」不在白名单内（当前允许：{', '.join(_allowed_hosts()) or '不限制'}）。"
            "如需接入请在 .env 的 MARKET_HUB_ALLOWED_HOSTS 追加该域名",
        )


def _hub_url(db: Session) -> str:
    return _get(db, HUB_URL_KEY).rstrip("/")


def _store_url(db: Session, path: str) -> str:
    hub = _hub_url(db)
    if not hub:
        raise ApiError(400, "VALIDATION_FAILED", "尚未配置 hub 地址，请先在应用市场填写 hub URL")
    return f"{hub}/api/v1/store/{path.lstrip('/')}"


def _instance_uid(db: Session) -> str:
    uid = _get(db, INSTANCE_UID_KEY)
    if not uid:
        uid = f"cenkor-datahub-{uuid.uuid4().hex[:16]}"
        _set(db, INSTANCE_UID_KEY, uid)
    return uid


def _instance_url(request: Request) -> str:
    base = str(request.base_url or "").rstrip("/")
    return base[:255]


def _ver_tuple(v: str) -> tuple[int, ...]:
    head = str(v or "").strip().lstrip("vV")
    cut = len(head)
    for i, ch in enumerate(head):
        if not (ch.isdigit() or ch == "."):
            cut = i
            break
    return tuple(int(x) for x in head[:cut].split(".") if x.isdigit())


def _is_newer(latest: str, installed: str) -> bool:
    if not latest or not installed:
        return False
    try:
        a = parse_semver(latest)
        b = parse_semver(installed)
    except Exception:  # noqa: BLE001
        a, b = _ver_tuple(latest), _ver_tuple(installed)
    if not a or not b:
        return False
    n = max(len(a), len(b))
    return (a + (0,) * (n - len(a))) > (b + (0,) * (n - len(b)))


# ── 状态与配置 ───────────────────────────────────────────────────────────────

@router.get("/status")
def market_status(db: Session = Depends(get_db), _: CurrentUser = Depends(_ADMIN)) -> dict:
    hub = _hub_url(db)
    token = _get(db, INSTANCE_TOKEN_KEY)
    installed = manager.list_extensions()
    return ok(
        {
            "hub_url": hub,
            "product": PRODUCT,
            "bound": bool(token),
            "account": _get(db, ACCOUNT_KEY),
            "instance_uid": _instance_uid(db),
            "installed_count": len(installed),
            "allowed_hosts": _allowed_hosts(),
        }
    )


@router.put("/hub")
def save_hub(payload: HubIn, db: Session = Depends(get_db), admin: CurrentUser = Depends(_ADMIN)) -> dict:
    value = payload.hub_url.strip().rstrip("/")
    _assert_url_allowed(value)
    _set(db, HUB_URL_KEY, value, admin.id)
    return ok({"message": "hub 地址已保存", "hub_url": value})


# ── 目录 ─────────────────────────────────────────────────────────────────────

@router.get("/catalog")
def market_catalog(db: Session = Depends(get_db), _: CurrentUser = Depends(_ADMIN)) -> dict:
    url = _store_url(db, f"apps?product={PRODUCT}&page=1&page_size=100")
    try:
        with httpx.Client(timeout=15) as client:
            resp = client.get(url)
    except Exception as exc:  # noqa: BLE001
        raise ApiError(502, "HUB_UNREACHABLE", f"hub 不可达：{exc}") from exc
    if resp.status_code != 200:
        raise ApiError(502, "HUB_ERROR", f"hub 返回 {resp.status_code}：{resp.text[:200]}")

    data = resp.json() or {}
    installed_map = {row["key"]: row for row in manager.list_extensions()}
    items = []
    for item in data.get("items", []) or []:
        key = item.get("app_key") or item.get("key")
        cur = installed_map.get(key)
        cur_version = cur.get("version", "") if cur else ""
        latest = str(item.get("latest_version") or item.get("version") or "")
        items.append(
            {
                "app_key": key,
                "name": item.get("name") or key,
                "version": latest,
                "description": item.get("description") or "",
                "summary": item.get("summary") or "",
                "icon": item.get("icon") or "",
                "category": item.get("category") or "",
                "category_label": item.get("category_label") or item.get("category") or "",
                "author": item.get("author") or "",
                "price": item.get("price"),
                "min_core_version": item.get("min_core_version"),
                "schema_version": item.get("schema_version"),
                "changelog": item.get("changelog") or "",
                "updated_at": item.get("updated_at"),
                "installed": bool(cur),
                "installed_version": cur_version,
                "installed_status": cur.get("status") if cur else None,
                "has_update": bool(cur and _is_newer(latest, cur_version)),
            }
        )
    return ok({"hub_url": _hub_url(db), "product": PRODUCT, "total": data.get("total", len(items)), "items": items})


# ── 安装 / 升级 ──────────────────────────────────────────────────────────────

def _download(db: Session, app_key: str, license_key: str | None) -> tuple[bytes, dict[str, str]]:
    if license_key:
        url = _store_url(db, f"cloud/packages/{app_key}?license_key={license_key}")
    else:
        url = _store_url(db, f"cloud/public/packages/{app_key}?product={PRODUCT}")

    headers: dict[str, str] = {}
    with httpx.Client(timeout=60, follow_redirects=False) as client:
        for _hop in range(4):
            try:
                resp = client.get(url)
            except Exception as exc:  # noqa: BLE001
                raise ApiError(502, "HUB_UNREACHABLE", f"下载扩展包失败：{exc}") from exc
            if resp.status_code in (301, 302, 303, 307, 308):
                location = resp.headers.get("Location", "")
                if not location:
                    raise ApiError(502, "HUB_ERROR", "hub 返回了空重定向")
                url = urljoin(url, location)
                _assert_url_allowed(url, "hub 重定向目标")
                continue
            if resp.status_code != 200:
                raise ApiError(
                    502,
                    "HUB_DOWNLOAD_FAILED",
                    f"下载 {app_key} 失败：HTTP {resp.status_code} {resp.text[:200]}",
                )
            headers = {k.lower(): v for k, v in resp.headers.items()}
            return resp.content, headers
    raise ApiError(502, "HUB_ERROR", "hub 重定向次数过多")


class LicenseIn(BaseModel):
    app_key: str = Field(min_length=1, max_length=64, pattern=APP_KEY_RE.pattern)
    license_key: str = Field(min_length=4, max_length=128)


def _activate_license(db: Session, app_key: str, license_key: str) -> dict:
    """拿授权码到 hub 换签名凭证（绑定本实例指纹），返回 token 与到期时间。"""
    url = _store_url(db, f"licenses/{license_key}/activate")
    body = {"instance_fp": _instance_uid(db), "domain": "", "version": settings.version}
    try:
        with httpx.Client(timeout=20) as client:
            resp = client.post(url, json=body)
    except Exception as exc:  # noqa: BLE001
        raise ApiError(502, "HUB_UNREACHABLE", f"连接授权中心失败：{exc}") from exc
    if resp.status_code != 200:
        try:
            reason = (resp.json() or {}).get("detail") or resp.text[:200]
        except Exception:  # noqa: BLE001
            reason = resp.text[:200]
        raise ApiError(400, "LICENSE_ACTIVATE_FAILED", f"授权激活失败：{reason}")
    data = dict(resp.json() or {})
    got = str(data.get("app_key") or "")
    if got and got != app_key:
        raise ApiError(400, "LICENSE_MISMATCH", f"授权码属于应用「{got}」，与当前「{app_key}」不符")
    return data


@router.post("/install")
def market_install(
    payload: InstallIn,
    request: Request,
    db: Session = Depends(get_db),
    admin: CurrentUser = Depends(_ADMIN),
) -> dict:
    manager.app = request.app
    app_key = payload.app_key
    data, headers = _download(db, app_key, payload.license_key)

    hub_product = headers.get("x-app-product", "")
    if hub_product and hub_product != PRODUCT:
        raise ApiError(422, "VALIDATION_FAILED", f"该扩展包属于产品「{hub_product}」，与本实例「{PRODUCT}」不符")
    expect_sha = headers.get("x-package-sha256", "")
    actual_sha = hashlib.sha256(data).hexdigest()
    if expect_sha and expect_sha != actual_sha:
        raise ApiError(502, "HUB_ERROR", "扩展包 sha256 与 hub 声明不一致，已拒绝安装")

    filename = f"{app_key}-{headers.get('x-app-version', 'latest')}.zip"
    manifest = manager.install_zip(filename, data)

    # 授权落账：Hub 是唯一发放入口（免费包走 public/packages、付费包必须有效授权码），
    # 能下到包就说明来源合规，把这份证据缓存在本地，加载/启用时据此放行。
    lic_error = ""
    if payload.license_key:
        try:
            info = _activate_license(db, manifest.key, payload.license_key)
            licensing.put_grant(
                db,
                manifest.key,
                status="active",
                source="hub_license",
                license_key=payload.license_key,
                token=info.get("token") or "",
                expires_at=info.get("expires_at") or None,
                instance_uid=_instance_uid(db),
                version=manifest.version,
                package_sha256=actual_sha,
            )
        except ApiError as exc:
            lic_error = exc.message
    else:
        licensing.put_grant(
            db,
            manifest.key,
            status="free",
            source="hub_free",
            instance_uid=_instance_uid(db),
            version=manifest.version,
            package_sha256=actual_sha,
        )

    enabled = False
    enable_message = ""
    if payload.enable:
        try:
            manager.enable_extension(manifest.key)
            enabled = True
        except ApiError as exc:
            enable_message = exc.message

    write_audit(
        db,
        "ext.market_install",
        request=request,
        actor_id=admin.id,
        actor_name=admin.username,
        target_type="extension",
        target_key=manifest.key,
        detail={
            "ext_key": manifest.key,
            "version": manifest.version,
            "source": "hub",
            "license_used": bool(payload.license_key),
            "enabled": enabled,
        },
    )
    db.commit()
    return ok(
        {
            "key": manifest.key,
            "name": manifest.name,
            "version": manifest.version,
            "installed": True,
            "enabled": enabled,
            "enable_message": enable_message,
            "license_error": lic_error,
        }
    )


# ── 设备码绑定 ───────────────────────────────────────────────────────────────

@router.get("/licenses")
def market_licenses(db: Session = Depends(get_db), _: CurrentUser = Depends(_ADMIN)) -> dict:
    """各已装扩展的授权状态（含判定结果），管理端据此提示「需授权」。"""
    items = []
    for rec in manager.list_extensions():
        key = rec["key"]
        required = bool(rec.get("license_required"))
        grant = licensing.get_grant(db, key)
        allowed, reason = licensing.evaluate(key, required, grant)
        row = licensing.status_of(db, key)
        left = licensing.days_left(grant)
        row.update(
            {
                "license_required": required,
                "granted": allowed,
                "days_left": left,
                "expiring": left is not None and left <= licensing.EXPIRING_DAYS,
                "reason": reason,
                "name": rec.get("name") or key,
                "installed_version": rec.get("version") or "",
                "installed_status": rec.get("status") or "",
                "loaded": bool(rec.get("loaded")),
            }
        )
        items.append(row)
    expiring = [i for i in items if i["expiring"]]
    return ok({"items": items, "total": len(items), "expiring": expiring})


@router.post("/licenses/activate")
def market_activate_license(
    payload: LicenseIn,
    request: Request,
    db: Session = Depends(get_db),
    admin: CurrentUser = Depends(_ADMIN),
) -> dict:
    """手工激活：已装扩展补授权码，激活成功后可直接启用。"""
    info = _activate_license(db, payload.app_key, payload.license_key)
    licensing.put_grant(
        db,
        payload.app_key,
        status="active",
        source="hub_license",
        license_key=payload.license_key,
        token=info.get("token") or "",
        expires_at=info.get("expires_at") or None,
        instance_uid=_instance_uid(db),
    )
    db.commit()
    write_audit(
        db,
        "ext.license_activate",
        request=request,
        actor_id=admin.id,
        actor_name=admin.username,
        target_type="extension",
        target_key=payload.app_key,
        detail={"app_key": payload.app_key, "expires_at": info.get("expires_at") or ""},
    )
    db.commit()
    return ok(
        {
            "app_key": payload.app_key,
            "status": "active",
            "expires_at": info.get("expires_at") or "",
            "seats": info.get("seats"),
            "model": info.get("model"),
        }
    )


@router.post("/bind/start")
def bind_start(request: Request, db: Session = Depends(get_db), admin: CurrentUser = Depends(_ADMIN)) -> dict:
    url = _store_url(db, "public/cloud/device/start")
    body = {
        "instance_name": "Cenkor DataHub 实例",
        "instance_url": _instance_url(request),
        "instance_uid": _instance_uid(db),
        "product": PRODUCT,
    }
    try:
        with httpx.Client(timeout=20) as client:
            resp = client.post(url, json=body)
    except Exception as exc:  # noqa: BLE001
        raise ApiError(502, "HUB_UNREACHABLE", f"hub 不可达：{exc}") from exc
    if resp.status_code != 200:
        raise ApiError(502, "HUB_ERROR", f"申请绑定码失败：{resp.status_code} {resp.text[:200]}")
    data = resp.json() or {}
    _set(db, DEVICE_CODE_KEY, str(data.get("device_code") or ""), admin.id)
    return ok(
        {
            "user_code": data.get("user_code"),
            "verification_uri": data.get("verification_uri"),
            "verification_uri_complete": data.get("verification_uri_complete"),
            "expires_in": data.get("expires_in"),
            "interval": data.get("interval", 5),
        }
    )


@router.get("/bind/poll")
def bind_poll(db: Session = Depends(get_db), admin: CurrentUser = Depends(_ADMIN)) -> dict:
    device_code = _get(db, DEVICE_CODE_KEY)
    if not device_code:
        return ok({"status": "idle"})
    url = _store_url(db, "public/cloud/device/poll")
    try:
        with httpx.Client(timeout=20) as client:
            resp = client.post(url, json={"device_code": device_code})
    except Exception as exc:  # noqa: BLE001
        return ok({"status": "error", "message": f"hub 不可达：{exc}"})
    if resp.status_code != 200:
        return ok({"status": "error", "message": f"{resp.status_code} {resp.text[:200]}"})
    data = resp.json() or {}
    status = data.get("status")
    if status == "approved":
        _set(db, INSTANCE_TOKEN_KEY, str(data.get("instance_token") or ""), admin.id)
        if data.get("instance_uid"):
            _set(db, INSTANCE_UID_KEY, str(data["instance_uid"]), admin.id)
        _set(db, ACCOUNT_KEY, str(data.get("account") or ""), admin.id)
        _clear(db, DEVICE_CODE_KEY)
        return ok({"status": "approved", "account": data.get("account")})
    if status in ("expired", "denied", "consumed"):
        _clear(db, DEVICE_CODE_KEY)
    return ok({"status": status})


@router.post("/bind/cancel")
def bind_cancel(db: Session = Depends(get_db), _: CurrentUser = Depends(_ADMIN)) -> dict:
    _clear(db, DEVICE_CODE_KEY)
    return ok({"message": "已取消绑定"})


@router.post("/bind/unbind")
def bind_unbind(db: Session = Depends(get_db), admin: CurrentUser = Depends(_ADMIN)) -> dict:
    token = _get(db, INSTANCE_TOKEN_KEY)
    if token:
        try:
            url = _store_url(db, "cloud/instance/revoke-self")
            with httpx.Client(timeout=20) as client:
                client.post(url, headers={"Authorization": f"Bearer {token}"})
        except Exception as exc:  # noqa: BLE001
            logger.warning("market.unbind_failed: %s", exc)
    _clear(db, INSTANCE_TOKEN_KEY)
    _clear(db, ACCOUNT_KEY)
    _clear(db, DEVICE_CODE_KEY)
    return ok({"message": "已解绑"})
