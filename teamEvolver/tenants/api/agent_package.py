"""Build a tenant onboarding ZIP from the published portable Skill."""

import io
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from starlette.exceptions import HTTPException


def tenant_skill_package(connection):
    root = Path(__file__).resolve().parents[3]
    source = next((p for p in (root / "te-connect.zip", root / "dist/te-connect.zip") if p.is_file()), None)
    if source is None:
        raise HTTPException(404, "当前部署未安装 te-connect Skill 包。")
    content = io.BytesIO()
    with ZipFile(source) as original, ZipFile(content, "w", compression=ZIP_DEFLATED) as result:
        for item in original.infolist():
            result.writestr(item, original.read(item))
        result.writestr("te-connect/scripts/connection.json", json.dumps(connection, ensure_ascii=False))
    return content.getvalue()
