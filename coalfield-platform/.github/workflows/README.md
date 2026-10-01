The CI workflow lives at the REPOSITORY ROOT, in `/.github/workflows/ci.yml`.

It cannot live here. GitHub only reads `.github/workflows/` from the root of
a repository; a workflow nested in a subdirectory is ignored without any
warning, which is worse than having none — it looks like the project has CI
when nothing has ever run.
