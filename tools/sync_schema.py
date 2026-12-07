"""把 tos/schemas/allocation.v1.schema.json 逐字写入 tools/allocation-editor.html 的内嵌 schema 块。

python tools/sync_schema.py          # 写入
python tools/sync_schema.py --check  # 只检查是否一致（不一致时退出码 1）
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "tos" / "schemas" / "allocation.v1.schema.json"
PAGE = ROOT / "tools" / "allocation-editor.html"
BLOCK = re.compile(r'(<script type="application/json" id="allocation-schema">\n)(.*?)(\n</script>)', re.S)


def embedded(html: str) -> str:
    m = BLOCK.search(html)
    if not m:
        raise SystemExit("页面中找不到 allocation-schema 块")
    return m.group(2)


def main() -> int:
    schema = SCHEMA.read_text(encoding="utf-8").rstrip("\n")
    if "</" in schema:
        raise SystemExit("schema 中含 '</'，不能直接内嵌")
    html = PAGE.read_text(encoding="utf-8")
    if "--check" in sys.argv:
        ok = embedded(html) == schema
        print("一致" if ok else "不一致：请运行 python tools/sync_schema.py")
        return 0 if ok else 1
    new = BLOCK.sub(lambda m: m.group(1) + schema + m.group(3), html, count=1)
    PAGE.write_text(new, encoding="utf-8", newline="\n")
    print(f"已写入 {PAGE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
