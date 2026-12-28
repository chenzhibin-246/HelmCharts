{{/* Derive the enabled input, mount and ports from one selected file. */}}
{{- define "datakit.traceInput" -}}
{{- if or (hasKey .Values.datakit "default_enabled_inputs") (hasKey .Values.datakit "otel_http") (hasKey .Values.datakit "otel_grpc") -}}
  {{- fail "Remove legacy datakit.default_enabled_inputs, otel_http and otel_grpc. Select a single dkconfig file." -}}
{{- end -}}
{{- if ne (len (.Values.dkconfig | default list)) 1 -}}
  {{- fail "This chart requires exactly one dkconfig entry." -}}
{{- end -}}
{{- $cfg := first .Values.dkconfig -}}
{{- if not (has $cfg.name (list "ddtrace.conf" "opentelemetry.conf")) -}}
  {{- fail "Select ddtrace.conf or opentelemetry.conf." -}}
{{- end -}}
{{- if ne $cfg.path (printf "/usr/local/datakit/conf.d/%s" $cfg.name) -}}
  {{- fail "dkconfig.path must match the file name under /usr/local/datakit/conf.d/." -}}
{{- end -}}
{{- $input := trimSuffix ".conf" $cfg.name -}}
{{- $toml := fromToml $cfg.value -}}
{{- if or (ne (len $toml) 1) (not (kindIs "map" $toml.inputs)) -}}
  {{- fail "dkconfig.value must be valid TOML with an inputs table." -}}
{{- end -}}
{{- $entries := index $toml.inputs $input -}}
{{- if or (ne (len $toml.inputs) 1) (not (kindIs "slice" $entries)) (ne (len $entries) 1) (not (kindIs "map" (first $entries))) -}}
  {{- fail (printf "Expected exactly one [[inputs.%s]] and no other inputs." $input) -}}
{{- end -}}
{{- $input -}}
{{- end -}}
