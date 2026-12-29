# Prompt changelog (CV and cover letter)

Every label in `versiones.json` needs an entry here: **what changed and why**. Every CV and
letter stores its `prompt_version` (`<label>+<hash>`), so this file explains any stored result.
Newest first.

## v1 (2026-12-18)
First tracked version. Baseline of the CV and letter prompts as they were in production after
#58 (canonical CV format: `Position | Company`, `• ` bullets, ` · ` skills), plus the inline
fragments (candidate context, letter context, greeting) that are now named pieces.
