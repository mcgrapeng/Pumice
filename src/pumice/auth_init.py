"""生成私有化部署的认证配置。

**为什么需要这个模块**：Pumice 未配置认证时**没有任何有效凭证**——不配
就不放行（ADR-007 的「未认证默认拒绝」）。客户第一次部署必须先生成
一份可用的 `auth.json`，否则服务起来了但一个请求都调不通。

    pumice-init-auth --output /etc/pumice/auth.json

生成的内容：

- 一个随机 API Key（256 位熵，base64url）
- 一个默认租户 `default`，带可调的并发/排队配额
- 文件权限 0600（里面有明文 Key）

**不覆盖已有文件**（除非 `--force`）——避免把客户已经配好的 Key 冲掉。
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
from pathlib import Path


def build_payload(
    tenant_id: str,
    label: str,
    api_key: str,
    max_concurrent: int,
    max_queued: int,
) -> dict[str, object]:
    return {
        "api_keys": {
            api_key: {"tenant_id": tenant_id, "label": label},
        },
        "tenants": {
            tenant_id: {
                "max_concurrent_tasks": max_concurrent,
                "max_queued_tasks": max_queued,
            }
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 Pumice 私有化部署的认证配置")
    parser.add_argument("--output", required=True, help="auth.json 的输出路径")
    parser.add_argument("--tenant-id", default="default", help="租户 id（默认 default）")
    parser.add_argument("--label", default="pumice", help="这个 Key 的用途标签")
    parser.add_argument("--api-key", default="", help="指定 API Key（默认随机生成）")
    parser.add_argument("--max-concurrent", type=int, default=4, help="并发任务上限")
    parser.add_argument("--max-queued", type=int, default=100, help="排队任务上限")
    parser.add_argument("--force", action="store_true", help="覆盖已存在的文件")
    args = parser.parse_args(argv)

    output = Path(args.output)
    if output.exists() and not args.force:
        print(f"{output} 已存在；加 --force 才会覆盖。", file=sys.stderr)
        return 1

    api_key = args.api_key.strip() or secrets.token_urlsafe(32)
    payload = build_payload(
        tenant_id=args.tenant_id,
        label=args.label,
        api_key=api_key,
        max_concurrent=args.max_concurrent,
        max_queued=args.max_queued,
    )

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    # 里面有明文 Key——只让属主可读。
    os.chmod(output, 0o600)

    print(f"已写入 {output}")
    print(f"API Key: {api_key}")
    print()
    print("用法：")
    print(f'  export PUMICE_AUTH_FILE={output}')
    print("  curl -H \"X-Pumice-Api-Key: $KEY\" http://127.0.0.1:8000/v1/health")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
