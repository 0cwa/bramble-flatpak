#!/usr/bin/env python3
"""Check the unsigned GitHub Pages artifact handoff without signing secrets."""

from __future__ import annotations

import argparse
from pathlib import Path
import re


WORKFLOW = Path(".github/workflows/pages-flatpak-repo.yml")
EXPECTED_ARCHES = ["x86_64", "aarch64"]


def step(workflow: str, name: str) -> str:
    """Return the YAML slice for a named workflow step."""
    heading = f"      - name: {name}\n"
    start = workflow.find(heading)
    if start == -1:
        raise AssertionError(f"Missing workflow step: {name}")
    body_start = start + len(heading)
    boundary = re.search(r"(?m)^(?: {0,5}\S| {6}- )", workflow[body_start:])
    end = body_start + boundary.start() if boundary else None
    return workflow[start:end]


def require(text: str, fragments: tuple[str, ...], context: str) -> None:
    """Assert every expected stripped line appears in a workflow slice."""
    lines = {line.strip() for line in text.splitlines()}
    for fragment in fragments:
        if fragment not in lines:
            raise AssertionError(f"{context}: missing {fragment!r}")


def check_contract(workflow_path: Path = WORKFLOW) -> None:
    """Verify the two-architecture Pages build/sign artifact handoff contract."""
    source = workflow_path.read_text(encoding="utf-8")
    architectures = re.findall(r"^          - arch: (\S+)\s*$", source, re.MULTILINE)
    assert architectures == EXPECTED_ARCHES, f"Expected architectures {EXPECTED_ARCHES}, found: {architectures}"

    require(
        step(source, "Upload unsigned architecture repository"),
        (
            "uses: actions/upload-artifact@v7",
            "name: bramble-ostree-${{ matrix.variant.arch }}",
            "bramble-ostree-${{ matrix.variant.arch }}.tar.gz",
            "bramble-ref-${{ matrix.variant.arch }}.txt",
            "bramble-commit-${{ matrix.variant.arch }}.txt",
            "if-no-files-found: error",
        ),
        "producer",
    )

    for arch in EXPECTED_ARCHES:
        download = step(source, f"Download unsigned {arch} architecture repository")
        require(
            download,
            (
                "uses: actions/download-artifact@v8",
                f"name: bramble-ostree-{arch}",
                f"path: inputs/bramble-ostree-{arch}",
            ),
            f"download ({arch})",
        )
        assert not re.search(r"^\s*(?:pattern|merge-multiple):", download, re.MULTILINE), (
            f"Download ({arch}) must use the exact single-artifact path, not a wildcard or merge-multiple"
        )

    consumer = step(source, "Validate, sign, and aggregate exact application refs")
    require(
        consumer,
        (
            "for arch in x86_64 aarch64; do",
            'artifact_dir="inputs/bramble-ostree-${arch}"',
            'archive="$artifact_dir/bramble-ostree-${arch}.tar.gz"',
            'ref_file="$artifact_dir/bramble-ref-${arch}.txt"',
            'commit_file="$artifact_dir/bramble-commit-${arch}.txt"',
            'expected_ref="app/${APP_ID}/${arch}/master"',
            'test -s "$archive" || { echo "Missing repository archive: $archive" >&2; exit 1; }',
            'test -s "$ref_file" || { echo "Missing application ref: $ref_file" >&2; exit 1; }',
            'test "$(<"$ref_file")" = "$expected_ref"',
            'test -s "$commit_file"',
            'validated_commit="$(<"$commit_file")"',
            '[[ "$validated_commit" =~ ^[a-f0-9]{64}$ ]]',
            'test "$(ostree rev-parse --repo="$source_repo" "$expected_ref")" = "$validated_commit"',
            'test "$(ostree rev-parse --repo=site/repo "$expected_ref")" = "$validated_commit"',
        ),
        "consumer",
    )
    assert consumer.rindex('= "$validated_commit"') < consumer.index("flatpak build-sign"), (
        "The signer must verify the tested commit before signing"
    )

    gate = step(source, "Check installed repository bundle")
    require(
        gate,
        (
            'bash tests/check-publication.sh installed "$bundle"',
        ),
        "installed gate",
    )
    assert source.index(gate) < source.index(step(source, "Archive validated architecture repository")), (
        "Installed bundle verification must precede archiving"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workflow", type=Path, default=WORKFLOW, help="Path to pages-flatpak-repo.yml")
    args = parser.parse_args()
    check_contract(args.workflow)
    print("Pages x86_64 + aarch64 validated commit / artifact handoff contract: OK")


if __name__ == "__main__":
    main()
