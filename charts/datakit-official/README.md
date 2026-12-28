# DataKit 官方部署方案与单协议配置

原生清单基于观测云 [DaemonSet](https://docs.guance.com/datakit/datakit-daemonset-deploy/#__tabbed_1_1) 和 [Deployment](https://docs.guance.com/datakit/datakit-daemonset-deploy/#__tabbed_1_2) 调整。这里的 values 仅配合[官方 Chart 2.21.0 原包](../datakit-2.21.0.tgz) 使用，镜像统一为 `pubrepo.guance.com/datakit/datakit:2.22.0`。仅需链路接收时可使用[轻量版 9、12 号](../datakit/README.md)。

**一套接收端只选择一行、一个安装方式。** 原 10、11 号及对应的原路径 values 现在只接收 DDTrace 链路。不要批量应用 `yaml/`，也不要叠加两种协议的 values。

| 控制器 | 链路协议 | 独立 YAML | 官方 Helm 参数 | 每份 ConfigMap |
| --- | --- | --- | --- | --- |
| DaemonSet | DDTrace | [10 号](../../yaml/10_datakit-official-daemonset.yaml) | [values-daemonset.yaml](values-daemonset.yaml) | 14 个文件 |
| DaemonSet | OpenTelemetry | [13 号](../../yaml/13_datakit-official-opentelemetry-daemonset.yaml) | [values-daemonset-opentelemetry.yaml](values-daemonset-opentelemetry.yaml) | 14 个文件 |
| Deployment | DDTrace | [11 号](../../yaml/11_datakit-official-deployment.yaml) | [values-deployment.yaml](values-deployment.yaml) | 4 个文件 |
| Deployment | OpenTelemetry | [14 号](../../yaml/14_datakit-official-opentelemetry-deployment.yaml) | [values-deployment-opentelemetry.yaml](values-deployment-opentelemetry.yaml) | 4 个文件 |

## 采集器与挂载

每份清单都把全部已启用的采集器写入同一命名空间的 `ConfigMap/datakit-conf`。每个键对应一个 TOML 文件，用 `subPath` 挂到 `/usr/local/datakit/conf.d/<采集器名>.conf`。Helm 的 [dkconfig](https://docs.guance.com/datakit/datakit-helm/) 列表生成相应的 ConfigMap 和挂载。启用名单 `ENV_DEFAULT_ENABLED_INPUTS` 与文件逐项对应，已去除重复的模块级环境变量。

- 节点版保留 `statsd`、`dk`、`cpu`、`disk`、`diskio`、`mem`、`swap`、`system`、`hostobject`、`net`、`host_processes`、`container`、`kubernetesprometheus`，再加所选链路采集器。Kubernetes Prometheus 按 Pod 和 Service 注解自动发现，PodMonitor、ServiceMonitor 发现保持关闭。
- 集中版默认 1 副本，启用 `statsd`、`dk`、`logfwdserver` 和所选链路采集器。上游 Deployment 列表里的 `logfwd` 已按[接收端配置](https://docs.guance.com/integrations/logfwdserver/) 改用 `logfwdserver.conf`，监听 TCP 9533。选举开关用空字符串关闭，详见[选举配置](https://docs.guance.com/datakit/election/)。
- 修改采集范围时同时调整启用列表、配置文件和挂载。Helm 需要提供完整的 `dkconfig` 列表。仅修改原生 ConfigMap 后，执行 `kubectl -n datakit rollout restart daemonset/datakit` 或 `kubectl -n datakit-deployment rollout restart deployment/datakit`，按实际工作负载二选一。[Kubernetes subPath 挂载说明](https://kubernetes.io/docs/concepts/configuration/configmap/)
- `ENV_DATAWAY` 仍直接保留在容器环境变量。请在私有副本中替换普通 DataWay 的完整 URL 和工作空间写入 Token。Helm 使用 `datakit.dataway_url`，无需单独创建 DataWay Secret。请勿将真实凭据提交到仓库。

## 节点采集范围

10、13 号清单与两份 DaemonSet values 面向使用标准 containerd 套接字的环境。容器采集只连接 `unix:///var/run/containerd/containerd.sock`。其他运行时或自定义路径需修改 `container.conf` 的 `endpoints` 并核对挂载。主机对象仍正常采集，`hostobject.conf` 的 `disable_cloud_provider_sync = true` 关闭云厂商元数据同步。需要云标签时可按环境恢复。

启用[注解自动发现](https://docs.guance.com/integrations/kubernetesprometheus/)后，集群内已有的匹配目标也可能被采集。部署前核对范围，避免 Pod 与其 Service 重复声明。下面示例放在工作负载的 `spec.template.metadata` 或 Service 的 `metadata` 下，端口需与目标 Pod 真实声明和监听的 `containerPort` 一致。

```yaml
annotations:
  prometheus.io/scrape: "true"
  prometheus.io/port: "8080"
  prometheus.io/path: "/metrics"
  prometheus.io/param_measurement: "orders"
```

默认每 30 秒采集一次。可通过 DataKit 的 `datakit_input_kubernetesprometheus_collect_pts_total` 和下游指标集核对。原生清单的 Pod 模板已更新配置摘要，后续自行修改 ConfigMap 内容时仍需更新摘要或执行滚动重启。

## 端口和权限差异

| 安装方式 | 接收地址（Service.命名空间） | 权限与存储 |
| --- | --- | --- |
| 原生或 Helm DaemonSet | `datakit-service.datakit` | 特权、宿主机网络与目录、集群 RBAC |
| 原生 Deployment | `dk-deploy.datakit-deployment` | 非特权，使用节点缓存目录，无额外集群 RBAC |
| Helm Deployment | `datakit-service.datakit-deployment` | 官方常规模板仍使用特权、宿主机网络与目录、集群 RBAC |

- DDTrace 使用 TCP 9529。OpenTelemetry 使用 HTTP 9529（基础路径 `/otel`）和 gRPC 4317。StatsD 使用 UDP 8125。官方 Chart 固定声明 4317 和 9533，实际由挂载的模块决定是否有接收器监听。原生清单只保留当前方案需要的端口。
- 节点方案与轻量版共用工作负载及服务名称，直接应用将改变现有接收端。宿主机网络的方案还需检查端口冲突。Helm 和原生资源的归属与选择器有差异，不能叠加安装。
- [7 号 Operator](../../yaml/7_datakit-operator-ddtrace-deployment.yaml) 对应 DDTrace，[8 号 Operator](../../yaml/8_datakit-operator-opentelemetry-deployment.yaml) 对应 OpenTelemetry。使用集中接收时按表中地址修改 `DD_AGENT_HOST`、`DD_JMXFETCH_STATSD_HOST` 或 `OTEL_EXPORTER_OTLP_ENDPOINT` 的主机名。先核对现有业务使用的探针，待新接收端就绪后再切换上游，重新创建需更新注入配置的业务 Pod。

## 本地验证

在仓库根目录选择上表的一份 values。Deployment 示例将发布名和命名空间都设为 `datakit-deployment`。以下命令只渲染模板。

```sh
chart=charts/datakit-2.21.0.tgz
values=charts/datakit-official/values-daemonset.yaml
ns=datakit
helm lint --strict "$chart" -n "$ns" -f "$values"
helm template "$ns" "$chart" -n "$ns" -f "$values"
```

升级前先备份现有 values，在私有文件中恢复必要的自定义项和真实下游地址，移除旧的 `ENV_INPUT_OTEL_*` 及其他重复的模块环境变量。不要沿用旧双协议配置。官方原包 SHA-256 为 `b9b3b345c63fe026db1170b035a0dd54184c2ae4666333c13eb4d86ba4927523`，可与[官方索引](https://pubrepo.guance.com/chartrepo/datakit/index.yaml)核对。
