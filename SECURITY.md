# Security Policy

## Reporting a vulnerability

**Please do not put vulnerability details in a public issue.**

This project has no private disclosure channel yet. Until it does, open an
issue on the repository that says only that you have a security report — no
reproduction steps, no affected endpoint, no payload — and a maintainer will
reply with a private contact to send the details to.

That is a deliberately awkward first step, and it exists because the
alternative is worse: an issue tracker is public the moment it is written to,
and every self-hosted instance stays vulnerable until its operator has had a
chance to update.

Please include, once you have a private channel:

- what an attacker can do, and what access they need to start
- the version or commit you tested
- reproduction steps

## Scope — what this software actually handles

Fabled Curator is self-hosted and holds things worth stating plainly, because
they shape what counts as a serious bug here:

- **Your library.** Pictures, posts and their text, which you
  may not want anyone else to see.
- **An off-site backup credential.** The secret key of the S3 bucket backups
  go to, encrypted at rest with a key kept outside the database. Anything that
  discloses or decrypts it is high severity.
- **Accounts and their passwords.** Every route except a share link's needs a
  signed-in account, and each account's role (admin, editor, viewer) decides
  what it may do; the server checks the role on every request. Passwords are
  stored as scrypt hashes, and sessions and invite links as SHA-256 hashes of
  random tokens, so a copy of the database signs no one in. Anything that lets
  a caller act without an account, act beyond its role, read another
  account's password or session, or reuse an invite is high severity.
- **What a viewer may see.** Admins and editors see the whole library. A
  viewer sees a picture only when it has been released to them, through its
  artist, a collection or a post, and the release's date has passed, and only
  when it isn't kept from viewers. One filter applies this to every read: the
  pictures, their files and thumbnails, and everything that describes them
  (tags, artists, series, search, suggestions, counts). An artist's profile
  shows its chosen banner and avatar to whoever can see the artist, even a
  banner the gallery hides, but never a picture kept from viewers. A route
  that lets a viewer see, download or learn of a picture that hasn't reached
  them, including before its date, is high severity.
- **Share links.** A link `/s/<token>/` shows one collection or post,
  read-only, to anyone holding it, and is the only way into the library
  without an account. The token is random, and only its SHA-256 hash is
  stored, so the database can't give a link back. A link stops working when
  it is turned off or expires; it never shows a picture kept from viewers, a
  picture outside its item, or anything of an item before the item opens.
  Its pages ask not to be indexed and send no referrer. Treat a link like a
  password for that one item: whoever holds it sees the item. A picture a
  browser has already loaded through a link may stay in that browser's cache
  for up to an hour after the link is turned off. A link that reaches past
  its item, keeps working after it is turned off or expires, or can be
  guessed or recovered from what Curator stores is high severity.
- **The first account.** While no account exists, whoever opens Curator first
  makes the admin. That page is open only for a few minutes after each start
  (15 by default). A way to make an account outside that window, or a second
  admin without an admin, is in scope.
- **Arbitrary media from the internet.** Imported files are decoded, hashed,
  thumbnailed and fed to ML models. Anything that turns a hostile file into
  code execution is in scope.

## Deployment posture — read this before reporting

Fabled Curator is designed to run **inside a private network, over plain
HTTP**, for its operator and the people they invite. It does not terminate
TLS or redirect to HTTPS; terminate TLS at your reverse proxy. When that proxy
reports HTTPS, the session cookie is marked Secure and HSTS is sent; over
plain HTTP neither is, so a LAN install keeps working. Which forwarding
header entries are believed is set by the trusted proxy hop count (one by
default, set in Settings › People), so a client can't claim HTTPS or another
address on its own.

Sign-in is not hardening for the open internet: there is no two-factor
sign-in, and failed sign-ins are only limited per address. Reports that reduce
to "the application is served over HTTP" or "there is no HSTS over plain
HTTP" describe those decisions rather than vulnerabilities. So do reports that
an admin can do something destructive: an admin runs the install.

What remains in scope is everything that crosses a boundary the software is
supposed to hold: between a visitor and the library, between one role and
another, between a viewer and what hasn't been released to them, between a
share link and everything outside its item, between untrusted imported
content and the host, between a
third-party origin and a signed-in browser, and between the credentials at
rest and anyone who isn't meant to have them.

## Supported versions

Fixes land on the `main` branch and reach the `:latest` image. There are no
maintained release branches — the supported version is the current one, and
the remedy for a security issue is to update.
