# HelmCharts
此仓库主要是用来配置或改造helm chart包。

## 用 YAML 初始化 GuanceDB 元数据库

[MySQL](yaml/0_mysql-statefulset.yaml) 和 [PostgreSQL](yaml/2_postgresql-statefulset.yaml) 首次使用空卷时分别创建 `guance_meta` 和 `scopedb_meta`。已有实例可在线补齐，保留原账号、Secret 和 PVC。操作前请阅读[新装、存量补齐及 NFS 注意事项](scripts/guancedb/README.md)。

## 官方原包与定制源码同步

[手动运行和检查报告](https://github.com/chenzhibin-246/HelmCharts/actions/workflows/sync-helm-charts.yml) · [上游与初始基准](config/chart-sources.yaml) · [查看待审核的 PR](https://github.com/chenzhibin-246/HelmCharts/pulls)

每周五北京时间 09:00 检查四个组件。手动运行选择 `main`，选择 `all` 或一个组件。默认尝试创建或更新两类独立 PR，勾选 `Report only` 仅作检查。工作流不会批准、合并 PR 或部署到集群。

| 组件 | 官方来源 | 除默认参数外的渲染测试 |
| --- | --- | --- |
| guancedb | `oci://pubrepo.guance.com/guancedb/guancedb` | logs、metrics、node22、logs + node22 |
| datakit-operator | [Helm 索引](https://pubrepo.guance.com/chartrepo/datakit-operator/index.yaml) | DDTrace、OpenTelemetry |
| launcher | [Helm 索引](https://pubrepo.guance.com/chartrepo/launcher/index.yaml) | examples/values-local.yaml |
| rustfs | [Helm 索引](https://charts.rustfs.com/index.yaml) | NFS、单节点 |

### 两类 PR 分开审核

1. **官方包和源码**（`automation/helm-upstream-*`）仅更新 `upstream/<组件>/`。保留版本化的 `.tgz` 及 `source.json`，将包内文件逐一校验并展开到 `source/`。以前只有压缩包的组件会在首次运行时补齐源码。这里由机器人维护，请把定制改动放在 `charts/`。
2. **定制源码**（`automation/helm-charts-*`）仅更新 `charts/<组件>/`。对比旧版官方文件、当前定制文件和新版官方文件。即使前一个 PR 已经合并，也会单独检查尚未升级的定制版本。保留本地独有文件、附加 values、凭据配置和 Helm 版本后缀。检查 PR 中模板、镜像、存储和权限的变化后再合并。

建议先审官方 PR，再审定制 PR。每类最多保留一个同步 PR，没有内容变化时不重复提交。不要在机器人分支手工提交。只合并官方 PR 不会更新部署目录。发布脚本会拒绝改动 `packages/`、`yaml/`、`bitnami/` 等白名单之外的路径。

### 合并策略和冲突处理

- 同主版本内选择最新稳定版，跳过预发布版本。阻止降级和已收录版本同版换包。官方包按 Helm 索引的同版本同地址摘要或 OCI 清单和层摘要验证。
- 首次定制升级使用配置里固定的旧包版本和 SHA-256。后续按 `Chart.yaml` 中的 `helmcharts.guance/upstream-version`、`helmcharts.guance/upstream-sha256` 选取基准，优先从当前归档或 Git 历史读取。找不到可信旧包时跳过该组件的源码更新。
- 仅官方改过的文件直接同步，保留本地修改。双方都改过时，模板使用 Git 三方合并，定制的 `values.yaml` 和 Chart 元数据只自动应用不冲突的标量变化。Operator 的 Chart 版本继续去掉前导 `v`，镜像标签保留原格式。Launcher 和 GuanceDB 保留原有版本后缀。
- 同位置冲突、删除与修改冲突、同名新增冲突或无法安全处理的结构变化会阻止该组件的**整份定制变更**。运行摘要会列出路径和原因。其他组件和官方归档可继续。人工处理时从 `main` 新建分支，对照官方源码调整并验证，只有确实完成适配后才更新上述基准注解。不要通过单独改版本号跳过冲突。
- 官方包和拟发布的定制源码分别用 Helm 4.3.3 执行 `lint`、`template`。RustFS 使用测试用 Secret 名称。检查失败的组件不会进入对应 PR。GitHub 运行报告和本次待审的官方文件保留 14 天。通过本地渲染不代表已经在集群完成升级或迁移验证。

### 本地复核

需要 Git、curl、Helm 4.3.3、Python 3.9+ 和 PyYAML 6.0.3。在仓库根目录运行以下命令，输出目录须在仓库外且为空。

```bash
python3 -B -m unittest discover -s scripts/helm-sync -v
out=$(mktemp -d)
python3 -B scripts/helm-sync/sync.py --chart all --output "$out"
cat "$out/report.md"
```

可用 `bash scripts/helm-sync/test-publish.sh` 测试两类 PR 的发布边界和去重。该测试使用临时 Git 仓库及模拟的 GitHub 接口，需要 jq。
