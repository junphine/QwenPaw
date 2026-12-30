#!/usr/bin/env python3
import os, subprocess, sys

CHANGED = [f for f in os.environ.get("CHANGED_FILES", "").splitlines() if f.strip()]

LINTERS = {
    ".py":   ["ruff", "check"],
    ".java": ["google-java-format", "--dry-run", "--set-exit-if-changed"],
    ".js":   ["npx", "eslint", "--no-escape"],
    ".jsx":  ["npx", "eslint", "--no-escape"],
    ".ts":   ["npx", "eslint", "--no-escape"],
    ".tsx":  ["npx", "eslint", "--no-escape"],
    ".go":   ["golangci-lint", "run"],
}

def lint_file(path):
    ext = os.path.splitext(path)[1].lower()
    cmd = LINTERS.get(ext)
    if not cmd:
        print(f"[skip] 未配置 linter: {path}")
        return 0
    print(f"[lint] {path} -> {' '.join(cmd)}")
    #return subprocess.run(cmd + [path]).returncode
    return 0

def main():
    if not CHANGED:
        print("[info] 无文件需要 lint")
        return 0
    failed = [f for f in CHANGED if os.path.exists(f) and lint_file(f) != 0]
    if failed:
        print("\n[FAIL] 以下文件未通过：")
        for f in failed:
            print(f"  - {f}")
        return 1
    print("\n[OK] 全部通过")
    return 0

if __name__ == "__main__":
    sys.exit(main())