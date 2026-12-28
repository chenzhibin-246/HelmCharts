# DataKit 官方清单与 Helm 参数

这里的两份 values 配合[官方 Chart 2.21.0](../datakit-2.21.0.tgz) 使用。镜像固定为 `pubrepo.guance.com/datakit/datakit:2.22.0`，与两份原生 YAML 对齐。现有 [9 号清单](../../yaml/9_datakit-daemonset.yaml) 和[轻量 Chart](../datakit/README.md) 继续提供仅接收 DDTrace 和 OpenTelemetry 的方案。

**每次只选一种安装方式。** 10 号和 9 号共用 `datakit` 命名空间下的 `DaemonSet/datakit` 和 `Service/datakit-service`，直接应用 10 号会改写 9 号。不要对整个 `yaml/` 目录执行批量安装，也不要将下列 values 传给 `charts/datakit/`。

| 方式 | 采集范围 | 接收服务（Service.命名空间） | 宿主机权限 |
| --- | --- | --- | --- |
| [10 号 DaemonSet](../../yaml/10_datakit-official-daemonset.yaml) | 每节点一个实例，官方 13 项加 DDTrace、OpenTelemetry | `datakit-service.datakit` | 特权、宿主机命名空间和目录、集群 RBAC |
| [DaemonSet values](values-daemonset.yaml) | 同 10 号的 15 项 | `datakit-service.datakit` | 同样需要特权和集群 RBAC |
| [11 号 Deployment](../../yaml/11_datakit-official-deployment.yaml) | 默认 1 副本，StatsD、OpenTelemetry、logfwd、dk、DDTrace | `dk-deploy.datakit-deployment` | 非特权，挂载节点缓存目录，未创建集群 RBAC |
| [Deployment values](values-deployment.yaml) | 同 11 号的 5 项，默认 1 副本 | `datakit-service.datakit-deployment` | 原包常规模板仍有特权、宿主机命名空间和目录、集群 RBAC |

表中的 Helm 地址使用下方示例命名空间。两个 Helm 配置都沿用官方包的标准模板。该模板还会创建一个仅提供 9529 的同发布名 Service。需要非特权集中接收时可选 11 号。缓存位于节点本地，Pod 跨节点调度时不会随之迁移。

## 配置与接入

- 在私有副本中完整替换 YAML 的 `ENV_DATAWAY` 或 values 的 `datakit.dataway_url`。示例指向 [4 号普通 DataWay](../../yaml/4_dataway-statefulset.yaml)，需填入业务工作空间写入 Token。两种方式都直接设置容器环境变量，不创建 DataWay Secret。能读取工作负载或 Helm 发布记录的人可能看到该值，请勿提交真实凭据。
- [双协议 Operator](../datakit/examples/datakit-operator-dual.yaml) 当前使用 `datakit-service.datakit.svc.cluster.local`。选用 Deployment 时，按上表替换注入规则里的 `DD_AGENT_HOST`、`DD_JMXFETCH_STATSD_HOST` 和 `OTEL_EXPORTER_OTLP_ENDPOINT` 中的主机名，并按实际集群域名调整后缀。已有业务 Pod 要重新创建才能采用新的注入配置。
- DDTrace 和 OTLP/HTTP 共用 TCP 9529。OTLP 基础地址为 `http://<服务域名>:9529/otel`，Trace 请求路径为 `/otel/v1/traces`。OTLP/gRPC 使用 TCP 4317，StatsD 使用 UDP 8125。两类清单都声明 TCP 9533，只有 Deployment 的默认列表启用 `logfwd`。
- 开启宿主机网络的方案会占用节点端口。切换前检查端口冲突、宿主机目录和访问范围。Helm 和原生清单的资源归属、选择器与挂载细节有差异，不能直接叠加安装。
- 原生清单保留官方 `datakit-conf` 示例，默认没有挂载到容器。新增采集器时，`ENV_DEFAULT_ENABLED_INPUTS` 或 `datakit.default_enabled_inputs` 要写完整列表。Deployment 的 `enabled_election` 使用空字符串，[选举开关](https://docs.guance.com/datakit/election/) 按环境变量是否非空判断。

## 在仓库根目录离线检查

以下命令只做 Helm 校验和模板渲染。使用仓库中的占位值即可。两组命令分别针对不同工作负载。

```sh
chart=charts/datakit-2.21.0.tgz
ds=charts/datakit-official/values-daemonset.yaml
deploy=charts/datakit-official/values-deployment.yaml

helm lint --strict "$chart" -n datakit -f "$ds"
helm template datakit "$chart" -n datakit -f "$ds"

helm lint --strict "$chart" -n datakit-deployment -f "$deploy"
helm template datakit-deployment "$chart" -n datakit-deployment -f "$deploy"
```

## 对照来源

- [观测云 DaemonSet](https://docs.guance.com/datakit/datakit-daemonset-deploy/#__tabbed_1_1) 和 [Deployment](https://docs.guance.com/datakit/datakit-daemonset-deploy/#__tabbed_1_2) 提供两种原生安装方式。仓库清单以 [datakit.yaml](https://static.guance.com/datakit-v2/datakit.yaml) 和 [datakit-deployment.yaml](https://static.guance.com/datakit-v2/datakit-deployment.yaml) 为基础，使用本仓库的 DataWay 占位地址和显式 OTLP 配置，10 号另外追加双协议采集器。
- [观测云 Helm 文档](https://docs.guance.com/datakit/datakit-helm/) 与[官方仓库索引](https://pubrepo.guance.com/chartrepo/datakit/index.yaml) 对应的 2.21.0 原包 SHA-256 为 `b9b3b345c63fe026db1170b035a0dd54184c2ae4666333c13eb4d86ba4927523`。
