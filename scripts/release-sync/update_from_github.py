#!/usr/bin/env python3
"""
脚本功能：
1. 从GitHub releases下载文件
2. 上传下载的文件到腾讯云COS（重名文件会被覆盖）
"""

import os
import sys
import requests
from release_assets import validate_channel, validate_names, verify_files
import tempfile
import argparse
import uuid
from pathlib import Path
from qcloud_cos import CosConfig
from qcloud_cos import CosS3Client
from qcloud_cos.cos_exception import CosServiceError

# 腾讯云配置
TENCENT_SECRET_ID = os.getenv("TENCENT_SECRET_ID")
TENCENT_SECRET_KEY = os.getenv("TENCENT_SECRET_KEY")
TENCENT_COS_BUCKET = "gankinterview-1300515830"  # 固定的bucket名称
TENCENT_COS_REGION = os.getenv("TENCENT_COS_REGION")

# GitHub配置 (版本号将通过参数传入)
GITHUB_REPO = "mikezhouhan/gank-interview-client-releases"
REQUEST_TIMEOUT = (10, 120)


class SyncError(RuntimeError):
    pass


def check_environment():
    """检查环境变量是否设置"""
    required_vars = ["TENCENT_SECRET_ID", "TENCENT_SECRET_KEY", "TENCENT_COS_REGION"]

    missing_vars = []
    for var in required_vars:
        if not os.getenv(var):
            missing_vars.append(var)

    if missing_vars:
        print(f"错误：缺少环境变量: {', '.join(missing_vars)}")
        print("请设置以下环境变量：")
        print("export TENCENT_SECRET_ID=your_secret_id")
        print("export TENCENT_SECRET_KEY=your_secret_key")
        print("export TENCENT_COS_REGION=your_region")
        print(f"注意：COS存储桶已固定为: {TENCENT_COS_BUCKET}")
        return False

    return True


def init_cos_client():
    """初始化腾讯云COS客户端"""
    try:
        config = CosConfig(
            Region=TENCENT_COS_REGION, SecretId=TENCENT_SECRET_ID, SecretKey=TENCENT_SECRET_KEY
        )
        client = CosS3Client(config)
        print("✓ 腾讯云COS客户端初始化成功")
        return client
    except Exception as e:
        print(f"✗ 腾讯云COS客户端初始化失败: {e}")
        return None


def download_github_release(temp_dir, version):
    """从GitHub下载release文件"""
    try:
        print(f"正在获取GitHub release信息 (版本: {version})...")

        # 构建API URL
        github_api_url = f"https://api.github.com/repos/{GITHUB_REPO}/releases/tags/{version}"

        # 获取release信息
        response = requests.get(github_api_url, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        release_data = response.json()

        assets = release_data.get("assets", [])
        if (
            release_data.get("tag_name") != version
            or release_data.get("draft")
            or release_data.get("prerelease")
        ):
            raise SyncError("需要指定版本的正式 Release")
        validate_names(version, [asset["name"] for asset in assets])
        download_dir = Path(temp_dir) / "downloads"
        download_dir.mkdir(exist_ok=True)

        downloaded_files = []

        for asset in assets:
            asset_name = asset["name"]
            download_url = asset["browser_download_url"]
            expected_size = asset.get("size")

            print(f"正在下载: {asset_name}")

            file_path = download_dir / asset_name
            partial_path = file_path.with_name(file_path.name + ".part")
            if partial_path.exists():
                partial_path.unlink()

            # 下载文件到临时后缀，避免把半截文件当作完整资产
            with requests.get(download_url, stream=True, timeout=REQUEST_TIMEOUT) as response:
                response.raise_for_status()
                with open(partial_path, "wb") as f:
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        if chunk:
                            f.write(chunk)

            actual_size = partial_path.stat().st_size
            if expected_size is not None and actual_size != int(expected_size):
                partial_path.unlink(missing_ok=True)
                raise SyncError(
                    f"{asset_name} 下载大小不一致: expected={expected_size}, actual={actual_size}"
                )

            partial_path.replace(file_path)

            downloaded_files.append(file_path)
            print(f"✓ 下载完成: {asset_name} ({actual_size} bytes)")

        return downloaded_files

    except Exception as e:
        print(f"✗ 下载GitHub release失败: {e}")
        return None


def list_cos_keys(cos_client, folder_name):
    """列出指定 COS 前缀下的对象 Key。"""
    keys = []
    marker = ""
    prefix = folder_name.rstrip("/") + "/"

    while True:
        kwargs = {
            "Bucket": TENCENT_COS_BUCKET,
            "Prefix": prefix,
        }
        if marker:
            kwargs["Marker"] = marker

        response = cos_client.list_objects(**kwargs)
        for obj in response.get("Contents", []):
            if not obj["Key"].startswith(prefix):
                raise SyncError("COS 返回了本次临时目录以外的对象，已停止清理")
            keys.append(obj["Key"])

        if str(response.get("IsTruncated", "")).lower() != "true":
            break

        marker = response.get("NextMarker")
        if not marker:
            break

    return keys


def delete_cos_keys(cos_client, keys):
    """批量删除 COS 对象。"""
    for index in range(0, len(keys), 1000):
        batch = keys[index : index + 1000]
        if not batch:
            continue

        cos_client.delete_objects(
            Bucket=TENCENT_COS_BUCKET, Delete={"Object": [{"Key": key} for key in batch], "Quiet": "true"}
        )


def remote_content_length(cos_client, key):
    """读取远端对象大小。"""
    response = cos_client.head_object(Bucket=TENCENT_COS_BUCKET, Key=key)
    value = response.get("Content-Length") or response.get("content-length")
    if value is None:
        raise SyncError(f"无法读取远端文件大小: {key}")
    return int(value)


def assert_remote_size(cos_client, key, expected_size):
    """校验远端对象大小与本地文件一致。"""
    actual_size = remote_content_length(cos_client, key)
    if actual_size != expected_size:
        raise SyncError(f"COS 文件大小不一致: {key}, expected={expected_size}, actual={actual_size}")


def sort_publish_files(files):
    """先发布安装包，最后发布更新元数据，避免客户端提前读到新 yml。"""

    def order(file_path):
        name = file_path.name
        if name.startswith("latest") and name.endswith((".yml", ".yaml")):
            return (2, name)
        if name.endswith((".yml", ".yaml")):
            return (1, name)
        return (0, name)

    return sorted(files, key=order)


def cleanup_staging_prefix(cos_client, staging_prefix):
    try:
        staging_keys = list_cos_keys(cos_client, staging_prefix.rstrip("/"))
        if staging_keys:
            delete_cos_keys(cos_client, staging_keys)
            print(f"✓ 已清理临时目录: {staging_prefix}")
    except Exception as e:
        print(f"⚠️ 清理临时目录失败，请手动检查 {staging_prefix}: {e}")


def promote_staged_files(cos_client, staging_prefix, folder_name, files):
    """把已校验的临时对象复制到正式路径。"""
    base_prefix = folder_name.rstrip("/")
    ordered_files = sort_publish_files(files)

    print("正在发布已校验文件到正式路径...")
    for file_path in ordered_files:
        final_key = f"{base_prefix}/{file_path.name}"
        staging_key = f"{staging_prefix}{file_path.name}"
        expected_size = file_path.stat().st_size

        print(f"正在发布: {file_path.name}")
        cos_client.copy_object(
            Bucket=TENCENT_COS_BUCKET,
            Key=final_key,
            CopySource={
                "Bucket": TENCENT_COS_BUCKET,
                "Region": TENCENT_COS_REGION,
                "Key": staging_key,
            },
        )
        assert_remote_size(cos_client, final_key, expected_size)
        print(f"✓ 发布完成: {file_path.name}")


def upload_files_to_cos(cos_client, files, folder_name):
    """上传文件到腾讯云COS临时目录并校验远端大小。"""
    staging_prefix = f"{folder_name.rstrip('/')}/.staging-{uuid.uuid4().hex}/"
    try:
        print(f"正在上传文件到腾讯云COS临时目录: {staging_prefix}")

        for file_path in files:
            file_name = file_path.name
            cos_key = f"{staging_prefix}{file_name}"
            expected_size = file_path.stat().st_size

            print(f"正在上传: {file_name} ({expected_size} bytes)")

            cos_client.upload_file(Bucket=TENCENT_COS_BUCKET, LocalFilePath=str(file_path), Key=cos_key)

            assert_remote_size(cos_client, cos_key, expected_size)

            print(f"✓ 临时上传并校验完成: {file_name}")

        print("✓ 所有文件临时上传完成")
        return staging_prefix

    except CosServiceError as e:
        print(f"✗ 上传文件到COS失败: {e}")
        cleanup_staging_prefix(cos_client, staging_prefix)
        return None
    except Exception as e:
        print(f"✗ 上传文件到COS失败: {e}")
        cleanup_staging_prefix(cos_client, staging_prefix)
        return None


def parse_arguments():
    """解析命令行参数"""
    parser = argparse.ArgumentParser(description="从GitHub下载release文件并上传到腾讯云COS")
    parser.add_argument("version", help="GitHub release版本号 (例如: v1.1.7)")
    parser.add_argument(
        "--folder", default="auto_updater", help="腾讯云COS目标文件夹 (默认: auto_updater)"
    )
    parser.add_argument("--no-clear", action="store_true", help="兼容旧命令，默认始终保留历史版本")
    return parser.parse_args()


def main():
    """主函数"""
    # 解析命令行参数
    args = parse_arguments()
    try:
        validate_channel(args.version, args.folder)
    except ValueError as error:
        sys.exit(str(error))

    print("开始执行GitHub到腾讯云COS的更新脚本...")
    print(f"目标版本: {args.version}")
    print(f"目标文件夹: {args.folder}")

    # 检查环境变量
    if not check_environment():
        sys.exit(1)

    # 初始化COS客户端
    cos_client = init_cos_client()
    if not cos_client:
        sys.exit(1)

    # 创建临时目录
    with tempfile.TemporaryDirectory() as temp_dir:
        print(f"使用临时目录: {temp_dir}")

        # 步骤1: 从GitHub下载文件
        print("\n=== 步骤1: 从GitHub下载文件 ===")
        downloaded_files = download_github_release(temp_dir, args.version)
        if not downloaded_files:
            print("✗ 下载失败，退出")
            sys.exit(1)

        try:
            verify_files(args.version, args.folder, downloaded_files)
        except Exception as error:
            sys.exit(f"安装包或签名校验失败，未写入 COS: {error}")

        # 步骤2: 上传到临时目录并校验
        print("\n=== 步骤2: 上传文件到腾讯云COS临时目录 ===")
        staging_prefix = upload_files_to_cos(cos_client, downloaded_files, args.folder)
        if not staging_prefix:
            print("✗ 上传或校验失败，正式目录不会被覆盖")
            sys.exit(1)

        try:
            # 步骤3: 发布到正式路径
            print(f"\n=== 步骤3: 发布文件到腾讯云COS {args.folder} ===")
            promote_staged_files(cos_client, staging_prefix, args.folder, downloaded_files)

            print("已保留其他版本的安装包")
        except Exception as e:
            print(f"✗ 发布失败: {e}")
            print("✗ 请检查 COS 正式目录，更新元数据通常会最后发布以降低半发布风险")
            sys.exit(1)
        finally:
            cleanup_staging_prefix(cos_client, staging_prefix)

    print("\n🎉 所有步骤完成！文件已成功从GitHub更新到腾讯云COS")


if __name__ == "__main__":
    main()
