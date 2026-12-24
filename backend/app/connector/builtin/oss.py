"""阿里云 OSS 连接器：S3 兼容协议，复用 S3Connector。"""
from __future__ import annotations

from app.connector.builtin.s3 import S3Connector
from app.connector.registry import register


@register
class OssConnector(S3Connector):
    type_key = "oss"
    supported_modes = ("full",)
    description = "阿里云 OSS / S3 兼容对象存储（CSV / JSON / JSONL）"
