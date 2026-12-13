"""Check that product.toml names the audience, and the pages to render when there is a UI.

A project with UI files or a command-line entry point (pyproject.toml [project.scripts], package.json "bin")
has users, so it needs a product file even when nobody wrote one.

Exit 0: pass, or NOT APPLICABLE (no UI files, no CLI entry point, and no product file declaring pages, text,
a CLI or an audience: a product file with only [brand] has no users to name). Exit 1: fail.
Run from the project directory. The product file is `.review-loop/product.toml`, else `product.toml`, or
the path given to `--product`; its format is in references/ux-product.md.
"""

import sys
from pathlib import Path

# The skill is a plain copy the user does not own: importing a sibling must not leave __pycache__ in it.
sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _ux_common as common  # noqa: E402 -- this directory is put on sys.path above


def main() -> int:
    """Run the check in the current directory."""
    args = common.parse_args(__doc__ or "")
    root = Path.cwd()
    config, parse_error = common.load_config(root, args.product)
    ui = common.find_ui_files(root)
    cli = common.detect_cli(root)
    has_toml = common.find_product(root, args.product) is not None
    # An unparsable or malformed product.toml might declare anything, so it fails rather than passing as not
    # applicable, as the other three scripts do.
    malformed = bool(parse_error) or bool(common.find_surface_problems(config, root))
    if not malformed and not common.has_surface(root, config):
        common.exit_not_applicable(
            "no human-facing surface (no UI files, no CLI entry point, and no product file declaring pages, "
            "text, a CLI or an audience)"
        )
    problems = [parse_error] if parse_error else []
    if not has_toml and cli:
        problems.append(
            "product file: missing (looked for .review-loop/product.toml and product.toml), but the project "
            f"has a command-line entry point ({cli}); a CLI has users: add a product file naming them, and "
            "the command under [surfaces] cli"
        )
    elif not has_toml:
        problems.append(
            "product file: missing (looked for .review-loop/product.toml and product.toml)"
        )
    # With no file, `config` is None and the audience problems are the five missing fields, named one by one.
    if not parse_error:
        problems += common.find_surface_problems(config, root) + common.find_audience_problems(
            config
        )
    if ui and not common.get_declared_pages(config):
        problems.append(
            f"surfaces.pages: not declared, but the project has UI files (first: {ui[0].relative_to(root)}); "
            "declare the pages to render"
        )
    if not problems:
        print("PASS: the product file names the audience")
        return 0
    print("FAIL: the product file is incomplete")
    for problem in problems:
        print(f"  - {problem}")
    print("Minimal example:")
    print("\n".join(f"  {line}" for line in common.EXAMPLE.splitlines()))
    return 1


if __name__ == "__main__":
    sys.exit(main())
