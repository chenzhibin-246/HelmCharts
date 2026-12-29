{{- define "launcher.fullname" -}}
{{- if eq .Release.Name "launcher" -}}launcher{{- else -}}{{ printf "%s-launcher" .Release.Name | trunc 63 | trimSuffix "-" }}{{- end -}}
{{- end -}}

{{- define "launcher.labels" -}}
app.kubernetes.io/name: launcher
app.kubernetes.io/instance: {{ .Release.Name | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service | quote }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" | quote }}
{{- end -}}

{{- define "launcher.image" -}}
{{- $tag := default .Chart.AppVersion .Values.image.tag -}}
{{- $image := printf "%s:%s" (required "image.repository is required" .Values.image.repository) $tag -}}
{{- if .Values.image.digest -}}
  {{- if not (regexMatch "^sha256:[0-9a-f]{64}$" .Values.image.digest) -}}{{ fail "image.digest must be sha256 followed by a colon and 64 lowercase hexadecimal digits" }}{{- end -}}
  {{- printf "%s@%s" $image .Values.image.digest -}}
{{- else -}}
  {{- $image -}}
{{- end -}}
{{- end -}}

{{- define "launcher.authName" -}}
{{- default (printf "%s-auth" (include "launcher.fullname" .)) .Values.auth.existingSecret -}}
{{- end -}}

{{- define "launcher.claimName" -}}
{{- default "persistent-data" .Values.persistence.existingClaim -}}
{{- end -}}

{{- define "launcher.pullSecrets" -}}
{{- if .Values.imageSecrets.existingSecret -}}
imagePullSecrets:
  - name: {{ .Values.imageSecrets.existingSecret | quote }}
{{- else if .Values.imageSecrets.username -}}
imagePullSecrets:
  - name: registry-key
{{- end -}}
{{- end -}}

{{/* Helm 会合并默认值和用户参数。仅将已知的公开初始值视为可被覆盖的回退值。 */}}
{{- define "launcher.publicPassword" -}}
{{- if eq (toString .Values.auth.password) "launcher@2026" -}}true{{- end -}}
{{- end -}}

{{- define "launcher.validate" -}}
{{- $customPassword := and .Values.auth.password (not (include "launcher.publicPassword" .)) -}}
{{- if and .Values.auth.existingSecret (or .Values.auth.passwordHash $customPassword .Values.auth.secretKey) -}}
  {{- fail "auth.existingSecret cannot be combined with inline credentials" -}}
{{- end -}}
{{- if and $customPassword .Values.auth.passwordHash -}}
  {{- fail "use only one of auth.password and auth.passwordHash" -}}
{{- end -}}
{{- if and .Values.imageSecrets.existingSecret (or .Values.imageSecrets.username .Values.imageSecrets.password) -}}
  {{- fail "use imageSecrets.existingSecret or inline registry credentials, not both" -}}
{{- end -}}
{{- if ne (empty .Values.imageSecrets.username) (empty .Values.imageSecrets.password) -}}
  {{- fail "imageSecrets.username and imageSecrets.password must be set together" -}}
{{- end -}}
{{- if and .Values.persistence.existingClaim .Values.persistence.volumeName -}}
  {{- fail "persistence.volumeName cannot be used with persistence.existingClaim" -}}
{{- end -}}
{{- if not (has .Values.service.type (list "ClusterIP" "NodePort" "LoadBalancer")) -}}
  {{- fail "service.type must be ClusterIP, NodePort or LoadBalancer" -}}
{{- end -}}
{{- if and .Values.rbac.create (eq .Values.serviceAccount.name "default") -}}
  {{- fail "do not bind the default ServiceAccount to a cluster role" -}}
{{- end -}}
{{- end -}}
