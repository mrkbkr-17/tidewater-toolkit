# Security

## Report a problem

Please report it privately, not in a public issue, pull request or discussion. On this repository's GitHub page open
**Security**, then **Report a vulnerability**. Only you and the maintainers can read it.

If that button is not there, open an issue that says only "I have a security problem to report", with no details, and
wait for a private way to send them.

Tell us, as far as you know:

- the toolkit version, and the tool you saw it in with that tool's version ([Upgrading](README.md#upgrading) has the
  command that shows the toolkit's);
- what someone could do with the problem, and what they need first (a sign-in, access to the machine);
- the steps to see it, in a tool's sample mode or an offline test if you can.

Leave out real passwords, keys, tokens, account numbers and other people's data. Test only on your own installation.

A problem in one tool (Tidewater S3, Tidewater Redshift) belongs in that tool's repository. Not sure which one?
Report it in the Tidewater Console's repository.

## What we promise

- **Fixes do not wait for the weekly release.** Once a fix is ready, it goes out the same day as a patch version
  (0.7.0 to 0.7.1), after the same tests as every release.
- **The tools follow.** The toolkit comes inside each tool, so the fix reaches people through a patch version of every
  tool it affects and a new release set. The advisory names those versions.
- **We say so.** Each fix gets a GitHub security advisory and a changelog entry that starts "Security fix:".
- **You choose when.** Nothing updates by itself. [Upgrading](README.md#upgrading) has the steps, and the way back.
- **Credit** in the advisory if you want it.

## Which versions get fixes

The newest toolkit release. Fixes are not made for older versions: upgrade to the newest to get them.

Nothing has been released yet. The promise above starts with the first Stable release set; until then fixes go to the
main branch.
