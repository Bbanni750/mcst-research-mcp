"""공개 저장소(mcst-research-mcp)용 폴더에 공개할 파일만 복사한다. 운영자용. 커밋·푸시는 하지 않는다.

  python scripts/build_public.py [대상 폴더]

내부 작업 메모(CLAUDE*.md), 설계·검증 기록, .env, 데이터는 넣지 않는다. 인증키나 개인 경로가 보이면 멈춘다.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

FILES = (
    ".env.example", ".gitignore", ".python-version", ".github/workflows/test.yml", "README.md", "CHANGELOG.md", "LICENSE",
    "manifest.json", "pyproject.toml", "uv.lock", "docs/api_notes.md", "docs/cloudrun_deploy.md", "docs/custom_connector.md",
    "docs/사용안내_틀.html",
    "deploy/cloudrun/Dockerfile",
)
TREES = {"src": (".py", ".json"), "tests": (".py",), "scripts": (".py", ".ps1")}
PRIVATE = re.compile(r"kys\d\d|C:\\+Users\\+kys|내 드라이브\\|claude\.ai/artifact/[A-Za-z0-9]{8}", re.I)


def main() -> None:
    from build_dist import _secrets

    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("C:/dev/mcst-research-mcp")
    files = [ROOT / f for f in FILES]
    for tree, exts in TREES.items():
        files += [p for p in (ROOT / tree).rglob("*") if p.is_file() and p.suffix in exts and "__pycache__" not in p.parts]
    secrets = _secrets()
    for p in files:
        data = p.read_bytes()
        if any(s in data for s in secrets):
            raise SystemExit(f"중단: {p.relative_to(ROOT)}에 인증키가 들어 있습니다.")
        if p.name != "build_public.py" and PRIVATE.search(data.decode("utf-8")):
            raise SystemExit(f"중단: {p.relative_to(ROOT)}에 개인 경로나 계정 이름이 들어 있습니다.")
    want = {p.relative_to(ROOT).as_posix() for p in files}
    out.mkdir(parents=True, exist_ok=True)
    if (out / ".git").is_dir():  # 이전에 공개했지만 지금은 없는 파일을 지운다(git이 관리하는 파일만)
        tracked = subprocess.run(["git", "-C", str(out), "ls-files", "-z"], capture_output=True, check=True).stdout
        for name in filter(None, tracked.decode("utf-8").split("\0")):
            if name not in want:
                (out / name).unlink(missing_ok=True)
    for p in files:
        dest = out / p.relative_to(ROOT)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dest)
    print(f"{len(files)}개 파일을 {out}에 복사했습니다(인증키 {len(secrets)}개로 검사).")


if __name__ == "__main__":
    main()
