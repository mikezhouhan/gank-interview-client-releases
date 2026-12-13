# Gank 客户端构建与更新

本仓库只维护构建、草稿与更新分发脚本。两个版本使用同一份私有桌面端源码快照。官网镜像独立发布。

## 运行构建

打开 Actions 中的 **Build desktop**，工作流分支选 `main`。

| 参数 | 默认值 | 用法 |
| --- | --- | --- |
| `edition` | `both` | `standard` 只构建标准版，`no-one` 只构建无面版 |
| `source_sha` | 留空 | 自动选最近一次桌面端导出。需要复现时指定已导出的主仓完整提交号 |
| `mode` | `draft` | `verify` 只验证。`draft` 为每个完整版本创建一个新草稿 |
| `full_validation` | `true` | 默认执行完整的成品检查 |

```bash
# 在本仓库验证两版，不创建 Release
gh workflow run release.yml --ref main -f mode=verify

# 只把某次已导出的无面版构建为草稿
gh workflow run release.yml --ref main -f edition=no-one -f mode=draft -f source_sha="$SOURCE_SHA"
```

在私有源码仓库修改版本并推送，等待 **Desktop source** 完成。如快照已过期或导出失败，在主仓 main 重跑导出，再指定其完整 SHA。工作流在开始时锁定提交号、产物 ID、摘要和版本号。没有可用导出时停止，避免用旧代码代替。

每个版本依次验证 Windows x64 和两种 macOS 架构产物的签名、完整性以及两份更新清单，共 11 个文件。工作流只创建草稿，遇到重复标签和已有版本会停止。重复检查同版本时选择 `verify`。核对草稿后分别手动发布，再按[分发说明](scripts/release-sync/README.md)更新 COS。

## 维护

- 使用 `default` 环境下的 `DESKTOP_ARTIFACTS_READ` 读取主仓 Actions 产物。建议令牌只授予主仓 Actions 只读权限。迁移期间兼容现有 `PRIVATE_REPO_ACCESS_TOKEN`，仅取快照的步骤读取此凭据。
- `DESKTOP_TRANSFER_KEY` 为随机 32 字节密钥的 64 位十六进制字符串。公开 Actions 只中转加密后的安装包和清单，保留一天。轮换时先等运行中的任务完成。
- 使用已有 macOS 签名、公证及 `GANK_UPDATE_SIGNING_KEY` 凭据。发布时的公钥位于主仓桌面端 `build/update-trust.json`，COS 校验副本为本仓库 `scripts/release-sync/update-trust.json`。轮换时先确认旧客户端兼容性。
- 工作流输入、文件名和摘要会交叉核对。禁止把整个源码、环境文件、未加密产物或含业务代码的编译缓存上传到公共缓存和 Actions 产物。
- 在本地运行 `node --test tests/transfer.test.cjs` 和 `python3 -B -m unittest discover -s tests`。Python 测试使用 `scripts/release-sync/requirements.txt` 中的依赖。
