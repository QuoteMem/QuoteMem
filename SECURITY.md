# Security policy

## Supported versions

Security fixes go into the latest release only.
Update to the latest version before you report a problem.

## Automatic updates

From 0.7.0, QuoteMem checks the public npm metadata for `quotemem` daily.
The request contains no installation ID, usage counts, messages, memory
content or keys. As with other downloads, the registry sees the network
address making the request. An update can also fetch packages and, for
the desktop app, a GitHub release file. QuoteMem checks the npm archive
against the registry integrity value and the desktop file against the
size and digest in that package. These checks detect damage or a file
that differs from the registry record. Updates trust the registry and
publishers, along with any Python package sources you configure. Only
use sources you trust to supply code that runs under your account.

To turn off these automatic checks and updates, open **Settings → Service**
and turn off **Automatic updates**, or set `QUOTEMEM_AUTO_UPDATE=off`
before first use. [Plugins installed by other tools](docs/agents.md#update-quotemem)
also follow those tools' own update settings.

## Report a vulnerability

Please do not open a public issue for a security problem.

Report it in private through GitHub:

1. Open the [Security tab](https://github.com/QuoteMem/QuoteMem/security) of this repository.
2. Choose **Report a vulnerability**.
3. Describe the problem, the version you use, and the steps to reproduce it.

You get an answer in the same private report.

A report file (`quotemem report`, or **Save a report file** in the console) is
made for an ordinary issue, which is public. When it belongs to a security
problem, attach it only to the private report.
