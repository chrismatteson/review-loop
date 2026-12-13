# Real-tool evidence

Runs of the check scripts against the real tools, which the pytest suite replaces with fakes (the ux_render
tests in `tests/test_pack_ux.py` cover ux_render.py's own logic with a fake `node`). Run on Linux x86_64 as a
non-root user, node 22, Playwright with Chrome Headless Shell 160 (chromium-headless-shell v1259),
tflint with the terraform ruleset 0.10.0, terraform from `/usr/local/bin`.

## ux_render.py with real Chromium: RAN

Fixtures: `fixtures/pass.html` (plain page) and `fixtures/fail.html` (one paragraph in `#bbb` on white). Each
was copied to `index.html` in a scratch project with this `.review-loop/product.toml`:

```toml
[audience]
users = "Engineers reading a status page"
age_band = "adult"
expertise = "expert"
reading_grade = 8
main_task = "Read the status"

[surfaces]
pages = ["index.html"]
viewports = ["320x640", "1280x800"]
```

Setup, in a scratch directory `/tmp/pw` (the project's `node_modules` was a symlink to it):

```
npm install --no-save playwright
npx playwright install chromium        # downloaded fine
```

The downloaded browser then did not start here: the image has no browser system libraries and no fonts, and
there is no root. What was done about it (an environment fix only; nothing in the skill changed):

- `chrome-headless-shell: error while loading shared libraries: libnspr4.so` -> `apt-get download` of
  libnspr4, libnss3, libatk1.0-0, libatk-bridge2.0-0, libdbus-1-3, libx11-6, libxcomposite1, libxdamage1,
  libxext6, libxfixes3, libxrandr2, libgbm1, libxcb1, libxkbcommon0, libasound2, libatspi2.0-0 and their
  dependencies, unpacked with `dpkg-deb -x` into a scratch directory and put on `LD_LIBRARY_PATH`.
- Then `Last resort fallback font is not available` / `SkFontMgr_FontConfigInterface ... Not implemented`
  (a crash, which ux_render.py reported as `browser.newContext: Target page, context or browser has been
  closed`) -> libfontconfig1 and fonts-dejavu-core unpacked the same way and a minimal `FONTCONFIG_FILE`
  pointing at them.

Commands, run from each scratch project with those two variables set:

```
python3 skills/review-loop/scripts/checks/ux_render.py
```

- `ux_render-pass.log`: both viewports `ok`, `PASS: 0 findings`, exit 0.
- `ux_render-fail.log`: `[contrast] html > body > main > p: 1.92:1 < 4.5:1 (#bbbbbb on #ffffff, 16px)` at both
  viewports, `FAIL: 2 findings`, exit 1.

## tflint and terraform: RAN

`fixtures/terraform/` has `main.tf` (an unused variable and variables/outputs without descriptions) and
`bad_fmt.tf` (a badly indented block; committed as `bad_fmt.tf.txt` so the repository's own `terraform fmt` gate does not flag a deliberately unformatted fixture; copy it back to `bad_fmt.tf` to rerun). `terraform-tools.log` is the exact output of, in that directory:

```
tflint --init --config <project>/skills/review-loop/references/configs/tflint.hcl
tflint --config <project>/skills/review-loop/references/configs/tflint.hcl
terraform fmt -check -diff
terraform init -backend=false
terraform validate
```

Results: tflint found 5 issues (unused declarations, undocumented variables and outputs), exit 2;
`terraform fmt -check` listed `bad_fmt.tf`, exit 3; `terraform validate` passed. The terraform plugin was
already installed, so `--init` needed no network. Nothing was checked beyond what the log shows.
