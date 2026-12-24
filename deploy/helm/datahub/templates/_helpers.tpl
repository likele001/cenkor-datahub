{{- define "datahub.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "datahub.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- $name := default .Chart.Name .Values.nameOverride -}}
{{- if contains $name .Release.Name -}}
{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" -}}
{{- end -}}
{{- end -}}
{{- end -}}

{{- define "datahub.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" }}
app.kubernetes.io/name: {{ include "datahub.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{- define "datahub.selectorLabels" -}}
app.kubernetes.io/name: {{ include "datahub.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "datahub.secretName" -}}
{{- printf "%s-secret" (include "datahub.fullname" .) -}}
{{- end -}}

{{- define "datahub.configMapName" -}}
{{- printf "%s-config" (include "datahub.fullname" .) -}}
{{- end -}}

{{- define "datahub.postgresHost" -}}
{{- if .Values.postgres.enabled -}}
{{- printf "%s-postgres" (include "datahub.fullname" .) -}}
{{- else -}}
{{- .Values.external.postgresHost -}}
{{- end -}}
{{- end -}}

{{- define "datahub.clickhouseHost" -}}
{{- if .Values.clickhouse.enabled -}}
{{- printf "%s-clickhouse" (include "datahub.fullname" .) -}}
{{- else -}}
{{- .Values.external.clickhouseHost -}}
{{- end -}}
{{- end -}}

{{- define "datahub.minioEndpoint" -}}
{{- if .Values.minio.enabled -}}
{{- printf "%s-minio:9000" (include "datahub.fullname" .) -}}
{{- else -}}
{{- .Values.external.minioEndpoint -}}
{{- end -}}
{{- end -}}

{{- define "datahub.envFrom" -}}
envFrom:
  - configMapRef:
      name: {{ include "datahub.configMapName" . }}
  - secretRef:
      name: {{ include "datahub.secretName" . }}
{{- end -}}
