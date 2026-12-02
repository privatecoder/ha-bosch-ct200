# Releasing

Every release goes through all steps, also for small fixes. Pull requests note which
README or `docs/` sections they changed, or why none needed a change.

1. **Version:** set `version` in `custom_components/bosch/manifest.json` (`vX.Y.Z`).
2. **Changelog:** add a `## vX.Y.Z – YYYY-MM-DD` section at the top of
   [CHANGELOG.md](CHANGELOG.md) with what changed and, if anything is needed, an
   *Upgrading* subsection. `tests/test_release_docs.py` checks format, order, content
   and that every release tag has a section.
3. **Documentation review:** read [README.md](README.md) and everything under `docs/`
   against the change: scope, requirements and minimum Home Assistant version (also
   `hacs.json`), installation, sign-in, options and feature groups, entities, devices,
   thermostat, mode rules, availability, energy statistics, actions (also
   `services.yaml`), languages, troubleshooting and removal. Update what is outdated,
   missing or wrong; mark investigation notes that no longer describe the current
   behaviour as historical.
4. **Translations:** new or changed texts exist in `strings.json`, `translations/en.json`
   and `translations/de.json`. Other languages may stay incomplete (English fallback);
   keep README → *Languages* correct.
5. **Privacy:** no personal data in new files, the diff, commit messages and tag
   messages, the PR title and description, the changelog or the release notes – no
   names, user names, private e-mail addresses, local paths, real gateway/device IDs,
   UUIDs, serial numbers, tokens, IP addresses or room names of a real home. Use
   placeholders such as `123456789`. Public technical identifiers (the GitHub account in
   the repository URL, the EasyControl app's public client ID, GitHub no-reply commit
   addresses) are expected. Maintainers additionally run their local private pattern
   check before pushing.
6. **Tests:** the full suite passes from a fresh checkout
   (`pip install homeassistant -r requirements_test.txt`, then
   `python -m pytest -q tests`). CI runs it against the Home Assistant versions listed
   in `.github/workflows/tests.yml`; keep the current release in that list.
7. **Release:** merge, tag `vX.Y.Z` on the merge commit and publish a GitHub release
   whose notes are the changelog section.
