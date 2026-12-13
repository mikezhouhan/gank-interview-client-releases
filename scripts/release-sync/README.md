# Release 资产上传脚本

用于把 GitHub Releases 资产同步到腾讯云 COS 或 Cloudflare R2。

## 目录结构

- `run_update.sh` / `update_from_github.py`：GitHub → 腾讯云 COS
- `run_update_r2.sh` / `update_to_r2.py`：GitHub → Cloudflare R2
- `requirements.txt`：Python 依赖

## GitHub → 腾讯云 COS

在本目录运行。凭据来自环境变量或本地 `.env.local` 中的 `TENCENT_SECRET_ID`、`TENCENT_SECRET_KEY` 和 `TENCENT_COS_REGION`。脚本优先使用当前 Python 环境，缺少依赖时在本目录建立 `.venv`。

```bash
# 示例，先确认相应的 GitHub Release 已正式发布
./run_update.sh v2.6.2 auto_updater --no-clear
./run_update.sh v2.6.3 no_one_auto_updater --no-clear
```

- 偶数补丁位对应标准版 `GankInterview`，奇数补丁位对应无面版 `Desktophelper`。版本或目录不匹配时在发起请求前停止。
- 校验 11 个文件的名称、版本、平台、签名、安装包大小和 SHA-512。拒绝草稿、预发布版本和混入的其他文件。
- 先上传临时目录并校验大小，再复制安装包、签名和两份更新清单。清单最后发布。跨文件发布无法一次完成，若中途失败，请核对两份清单后用原版本重新操作。
- 兼容 `--no-clear`，省略也会保留其他版本。只删除本次临时目录中的文件。重新同步某个版本仍会更新同名文件和清单。

## GitHub → Cloudflare R2

依赖环境变量：
- `AWS_ACCESS_KEY_ID`
- `AWS_SECRET_ACCESS_KEY`
- `AWS_DEFAULT_REGION`（可选，默认 `us-east-1`）
- `R2_ENDPOINT`
- `R2_BUCKET`

示例：
```bash
chmod +x run_update_r2.sh

# 清空后上传
./run_update_r2.sh v1.7.5 auto_updater

# 不清空目录，直接覆盖
./run_update_r2.sh v1.0.2 auto_updater --no-clear
./run_update_r2.sh v1.0.3 no_one_auto_updater --no-clear
```

## 说明

- 默认目标仓库：`mikezhouhan/gank-interview-client-releases`
- 版本号参数为 GitHub Release tag（如 `v1.7.5`）
