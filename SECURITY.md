# Security

## Supported versions

Only the [latest version](https://pypi.org/project/scarfile/) gets security fixes.

## Report a vulnerability

Please don't describe it in a public issue. [Report it in private](https://github.com/zorzalabs/scarfile/security/advisories/new) instead. The link opens a form on GitHub, and only you and the maintainers can see what you send. You need a GitHub account for it. Say which version you use, and how to reproduce it, best with a small git repository.

scarfile is a small project, so an answer can take some days. Once there is a fix, the changelog and a security advisory describe the problem, and name you if you like.

## What matters most here

scarfile reads repositories that someone else may have written, and its answers go to coding agents. These are the problems we most want to hear about:

- It reads or writes files outside the repository, through a path, a symlink or a diff.
- A commit message, file name, git setting or file in the repository makes it run a command.
- Something other than protocol messages ends up in the output of `scarfile mcp`.
- It connects to the network. scarfile is meant to work fully offline.

Text from the history, such as a commit message, is passed on to the agent as it is. That an agent could follow instructions in it is a known limit, as with every tool that reads a repository. Ways to make this safer are welcome as a normal issue.
