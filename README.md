# HelmCharts
此仓库主要是用来配置或改造helm chart包。

## 官方 Helm 包同步

[运行同步或查看报告](https://github.com/chenzhibin-246/HelmCharts/actions/workflows/sync-helm-charts.yml) · [上游源和定制基准](config/chart-sources.yaml)

每天北京时间 03:17 从 `main` 检查以下四个组件。手动运行请选择 `main`，在 `Chart` 中选择 `all` 或单个组件。勾选 `Report only` 只生成报告与校验过的候选包。默认提交到独立分支，创建或更新同一个待审 PR。工作流不会批准、合并 PR 或连接 Kubernetes 集群。

| Chart | 官方来源 | 渲染时额外验证的仓库配置 |
| --- | --- | --- |
| guancedb | `oci://pubrepo.guance.com/guancedb/guancedb` | logs、metrics、node22、logs + node22 |
| datakit-operator | [Helm 索引](https://pubrepo.guance.com/chartrepo/datakit-operator/index.yaml) | DDTrace、OpenTelemetry |
| launcher | [Helm 索引](https://pubrepo.guance.com/chartrepo/launcher/index.yaml) | examples/values-local.yaml |
| rustfs | [Helm 索引](https://charts.rustfs.com/index.yaml) | NFS、单节点 |

### 审核同步 PR

- **只会更新 `upstream/<chart>/`**。每个目录保留一个带版本的官方 `.tgz` 和记录来源、版本、SHA-256 的 `source.json`。历史版本可从 Git 找回。合并只归档上游包，定制的 `charts/`、镜像、values、独立 YAML 和交付包均保持不变。
- 初次运行按配置中的官方基准查找同主版本的最新稳定版。后续对照已合并的原包。遇到跨主版本仅报告，预发布版跳过。不要在机器人分支手工提交，二次开发请另开分支，完成适配后更新基准。
- 审核 PR 的文件差异清单。首次若旧包已下架或摘要无法验证，则只展示候选包与定制目录的差异。不会把未经校验的旧包当作可信基准。Operator 上游版本可能带 `v`，原包保留该格式，Helm 4 的版本警告会在报告里标出。
- 同时对官方包和定制目录执行 Helm 4.3.3 的 `lint` 和 `template`。除分开渲染外，GuanceDB 还验证 logs 与 node22 的组合。RustFS 使用占位的已有 Secret 名称。检查不包含在线升级、数据迁移或集群验收。报告与候选包在 Actions 中保留 14 天。
- 候选包摘要错误、降级、同版换包、渲染失败或人工修改待审分支时会阻止发布。检查失败请看运行摘要并修复后重试。需要在 Actions 的 General 设置中允许创建 PR，令牌默认权限可保持只读。

### 本地复核

安装 Helm 4.3.3、Python 3.9+ 和 PyYAML 6.0.3 后，在仓库根目录运行以下命令。输出目录须在仓库之外且为空。

```bash
python3 -B -m unittest discover -s scripts/helm-sync -v
out=$(mktemp -d)
python3 -B scripts/helm-sync/sync.py --chart all --output "$out"
cat "$out/report.md"
```

可用 `bash scripts/helm-sync/test-publish.sh` 在临时 Git 仓库测试开 PR、去重和目录保护，依赖 Git、jq 和 sha256sum。测试不会访问真实远端。
