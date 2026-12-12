# Emergency release

How a security fix ships from this repository without waiting for the normal release cadence. Response targets and
how to report a vulnerability are in the organisation's [SECURITY.md](https://github.com/arkwarden-io/.github/blob/main/SECURITY.md).

1. **Keep it private.** Open a draft security advisory for the report in this repository (**Security → Advisories →
   New draft security advisory**), and request a CVE from it if one applies. Prepare the fix in the advisory's
   temporary private fork. Actions don't run there, so run the tests locally.
2. **Fix PR.** When the fix is ready, open it against `main` as a `fix:` commit (`fix!:` if it changes behaviour
   users rely on). Every required check runs, as on any pull request; none is skipped. Merge it as soon as
   they pass, to keep the window between the public fix and the release short.
3. **Dependency cooldowns don't hold a fix back.** The cooldowns in `.github/dependabot.yml` delay only
   Dependabot's version updates. Dependabot security updates ignore them, and the fix PR can bump any
   dependency by hand.
4. **An upstream fix less than 24 hours old.** The packages here repackage Import's signed release archives and
   compile nothing, so an upstream fix lands in `arkwarden-import` (see its `EMERGENCY-RELEASE.md`).
5. **Release.** A fix in the binaries ships first as an `arkwarden-import` release. Then run
   `gh workflow run release.yml -f tag=vX.Y.Z -f dry_run=false`. It verifies that release's signed archives,
   repackages them, tests the wheels on every platform, rebuilds and compares them, and uploads them to PyPI
   through trusted publishing (job `publish-pypi`, environment `pypi`). A fix in this repository's own code
   (types, client or scripts) is released the same way, from the Import release the packages are built from.
6. **Check what shipped.** PyPI lists every `arkwarden-import*` project at the new version, with its
   trusted-publisher provenance.
7. **Publish the advisory.** Publish the draft advisory, naming the fixed version. Published advisories reach
   the GitHub Advisory Database, which drives Dependabot alerts for everyone who depends on the `arkwarden-import*` packages.
8. **Tell users who pin.** Projects that pin an exact version or hash keep the vulnerable one until they update it. The advisory names the fixed version.
