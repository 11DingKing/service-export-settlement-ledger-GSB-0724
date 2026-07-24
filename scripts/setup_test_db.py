#!/usr/bin/env python
import subprocess
import sys


def run(cmd):
    print(f"Running: {cmd}")
    result = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    if result.returncode != 0 and "already exists" not in result.stderr:
        print(f"STDERR: {result.stderr}")
    return result


def main():
    run("createdb settlement_test 2>/dev/null || echo 'DB may already exist'")
    print("Test database ready.")


if __name__ == "__main__":
    main()
