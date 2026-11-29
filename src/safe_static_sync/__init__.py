"""
``safe_static_sync``: local folders kept in step with an append-only remote file store.

Usage
=====

Name what folders you want to sync and where to publish them in your ``pyproject.toml``::

    [tool.safe-static-sync]
    base = "site"
    roots = ["images", "files"]

    [tool.safe-static-sync.remotes.aws]
    type = "s3-dynamodb"
    bucket = "example-bucket"
    lock-table = "example-lock-table"

Anytime you want to pull down the latest version of all files, or upload any local
changes or new files in one of your `roots`, simply run::

    $ uv [tool] run safe-static-sync sync      # pull down updates and upload local changes

Because of the validation dont in the background, you can add, edit, rename and delete
files there as you would in any other folder---re-run the `sync` command at anhy time to
"publish" all of your updates. Every version ever published is kept available in
perpetuity (e.g., like you would expect for `git` commits).

If there's ever a conflict (e.g., you've modified a file both locally and a different
version has been uploaded from somewhere else), you'll automatically be notified during
sync, and given instructions on how to choose a resolution. When you're ready::

    $ uv [tool] run safe-static-sync resolve   # publish the decisions made after sync reports a conflict

Although rarely needed, the tool also provides commands dry-runs, status checks, history
traversal, integrity checking, merging diverged remotes and destroying published bytes;
see `Commands`_.

Purpose
=======

Some folders are worth keeping in every version they ever had, and worth reaching from
any computer---for example CAD files, game assets, website "static" assets, etc. This
package keeps such folders in step with a remote file store. Each computer used to work
with the store can treat them as ordinary folder(s): adding, editing, renaming and
deleting files as usual---with a single command to "publish" any changes that's safe to
run even if others have published changes in parallel.

It was written for a website whose ``site/images`` and ``site/files`` are served at
``/images`` and ``/files``, and the examples below use that layout. Nothing in it
requires the remote to be a website.

Goals
-----

1. **Nothing is lost.** Every version of every file ever published is kept
   forever, on the remote and on every computer that syncs. The history of
   any path can be walked from its current version back to its first.
2. **Append-only.** The history only grows. Published bytes are never
   altered; published history records are never changed or removed.
   (The single, deliberate exception is ``scrub``; see `Scrubbing`_.)
3. **One writer at a time.** A lock held on the remote guarantees that two
   computers cannot publish simultaneously and clobber each other.
4. **Free to run.** Usage stays inside the AWS free tier: on-demand S3 and a
   provisioned DynamoDB table at minimum capacity. See `Cost`_.
5. **Backend-agnostic.** The core speaks to two small abstract interfaces,
   an object store and a lock. S3 with DynamoDB is the first implementation,
   not an assumption.
6. **History travels with the files.** The history and every old version are
   stored on the remote beside the current files and are exactly as readable
   as they are: public, where the remote is a public website.
7. **Transparent.** The history is a plain text file that can be read, diffed
   and repaired with standard tools.
8. **No unnecessary dependencies.** Every dependency is something that can
   break or disappear under a tool meant to run untouched for years. One is
   taken only where writing and maintaining the same thing here would be the
   greater risk, as with a storage service's official client. Everything
   else, (e.g. the (RFC 9562-based) UUIDv7 generator), is standard library.
9. **No guessing.** When two changes compete for one live path, nothing is
   published for that path until the user has chosen. See `Conflicts`_.

Git does not track the contents of the two folders, only a ``.gitkeep``.


Vocabulary
==========

root
    One of the synced folders named in `Configuration`_; in the examples,
    ``images`` or ``files``.
live path
    Where a file appears to the user, relative to its root, and the key its
    current bytes are published under on the remote: ``posters/aps-2019.pdf``
    in root ``files`` is published as ``files/posters/aps-2019.pdf``.
blob
    A stored file, identified by the ``sha`` (SHA-256, lowercase hex) of its
    bytes. Identical bytes are stored once per root, however many paths or
    versions use them.
version
    The statement "at this upload event, this live path became this blob"
    (or, for a tombstone, "was deleted"). Identified by its ``uuid``.
uuid
    A UUIDv7 minted for each upload event. Its first 48 bits are Unix
    milliseconds, so uuids sort by time and no separate timestamp is stored.
    Every new uuid is greater than every uuid already in the history. ``ts``
    below means those 48 bits as 12 hex digits, which are also the first 12
    hex digits of the uuid.
history
    ``.history.jsonl`` in the base folder: the database. One JSON object per line.
remote
    A named remote file store: its storage plus its lock, behind the
    two interfaces described in `Backends`_. Names are chosen in
    `Configuration`_. The name ``local`` is reserved for this computer's
    working tree.
cache
    The local copy of the history. It only ever contains records that the remote
    has published.
conflict
    A live path with more than one candidate for its current bytes and no
    basis for the tool to choose between them.
quarantine
    ``{root}/.history/quarantine/``: bytes from the working tree that are
    not, or not yet, a version of anything. It exists only on this computer,
    is never uploaded, and is never emptied by this package.


The history
===========

Format
------

A UTF-8 text file with one JSON object per line, keys sorted, lines sorted
by ``(uuid, kind)``. That ordering is canonical: two histories holding the
same records are byte-for-byte identical, and a normal publish only adds lines at
the end. There are three kinds of record. Records are immutable.

``blob``: bytes were stored for the first time. Key: ``(root, sha)``. ::

    {"kind": "blob",
     "uuid": "01a2216e-db78-7c3e-9b1d-2f4a6c8e0b13",   upload event that stored it
     "root": "files",
     "sha": "9a02c4e1...",                              64 hex characters
     "size": 183422,                                    bytes
     "mtime_ns": 1795857243000000000,                   file mtime when stored
     "name": "2026-11/01a2216edb78-9a02c4e1-brunocv.pdf"}   path inside .history

``version``: a live path changed. Key: ``uuid``. ::

    {"kind": "version",
     "uuid": "01a27ba6-1278-7d02-8e4f-6a7b8c9d0e1f",
     "root": "files",
     "path": "brunocv.pdf",                             '/'-separated
     "ext": "pdf",                                      final suffix, '' if none
     "sha": "c41d77ab...",                              null for a tombstone
     "prev": ["01a2216e-db78-7c3e-9b1d-2f4a6c8e0b13"]}  parent version uuids

``prev`` lists the versions of the same ``(root, path)`` that this one
supersedes: empty for the first version of a path, one entry normally, two
or more for a merge (see `Merging two histories`_). ``sha`` must name a ``blob``
record in the same root, or be ``null``.

``scrub``: a blob's bytes were destroyed. Key: ``(root, sha)``. See `Scrubbing`_. ::

    {"kind": "scrub",
     "uuid": "...",                                     the scrub event
     "root": "files",
     "sha": "9a02c4e1...",                              the blob destroyed
     "version": "01a2216e-db78-7c3e-9b1d-2f4a6c8e0b13"} the version it was asked for

Derived facts
-------------

* *Scrubbed* version: one whose ``sha`` is named by a ``scrub`` record in
  its root. Its records are intact and its bytes are gone.
* *Heads* of a path: its versions that no other version lists in ``prev``.
  A healthy history has exactly one head per path.
* *Current version* of a path: its head. The path is *live* if the head has
  a ``sha`` and *deleted* if the head is a tombstone.
* *History* of a path: follow ``prev`` from the head.

.. mermaid::

    flowchart RL
        subgraph versions of files/brunocv.pdf
            v4["01a3750e.. tombstone"] -->|prev| v3["01a27ba6.. sha c41d77ab"]
            v3 -->|prev| v2["01a2216e.. sha 9a02c4e1"]
            v2 -->|prev| v1["01957beb.. sha 77fe0b32"]
        end
        subgraph blobs of root files
            b3[("c41d77ab")]
            b2[("9a02c4e1")]
            b1[("77fe0b32")]
        end
        v3 -.-> b3
        v2 -.-> b2
        v1 -.-> b1
        other["files/cv/2026.pdf<br/>01a2216f.. sha 9a02c4e1"] -.-> b2

Two versions with the same bytes share one blob: copying, renaming or
reverting a file adds a ``version`` line and stores nothing.

Why a text file
---------------

The history is a few hundred lines at most. Keeping it as text makes
"append-only" literal, gives the canonical bytes that make two copies
directly comparable, holds the list-valued ``prev`` without a join table,
and is readable in a browser. The integrity rules a database engine would
enforce (unique keys, ``sha`` and ``prev`` resolving, one head per path)
are checked every time the history is loaded, and a history that fails is
refused.


Layout
======

On each computer
----------------

::

    site/
    |-- .history.jsonl                       the cache of the history (gitignored)
    |-- images/
    |   |-- .gitkeep
    |   |-- me.jpg                           -> .history/2026-11/01a2216edb78-5be0a913-me.jpg
    |   |-- research/
    |   |   `-- parabs.jpg                   -> ../.history/2026-12/01a27ba61278-e07c1d44-research-parabs.jpg
    |   `-- .history/
    |       |-- 2026-11/
    |       |   |-- 01a2216edb78-5be0a913-me.jpg
    |       |   `-- 01a2216edb78-31f9c0d2-research-parabs.jpg     previous bytes
    |       `-- 2026-12/
    |           `-- 01a27ba61278-e07c1d44-research-parabs.jpg     current bytes
    `-- files/
        |-- .gitkeep
        |-- brunocv.pdf                      -> .history/2026-12/01a27ba61278-c41d77ab-brunocv.pdf
        |-- cv/
        |   `-- 2026.pdf                     -> ../.history/2026-11/01a2216edb78-9a02c4e1-brunocv.pdf
        `-- .history/
            |-- 2026-11/
            |   `-- 01a2216edb78-9a02c4e1-brunocv.pdf
            `-- 2026-12/
                `-- 01a27ba61278-c41d77ab-brunocv.pdf

* Each root has its own ``.history`` folder with one subfolder per calendar
  month (``YYYY-MM``, UTC, from the blob's uuid) and a flat list of blobs
  inside each.
* A blob is named after the upload event and live path that first stored
  its bytes::

      f"{ts}-{sha[:8]}-{'-'.join(path.with_suffix('').parts)}.{ext}"

  ``ts`` is 12 hex digits and the sha prefix 8, so a name is 22 characters
  plus the flattened path. A path with no suffix gets no trailing dot. The
  name is recorded in the ``blob`` record and is never parsed; if a name is
  already taken, a new uuid is minted.
* Outside ``.history``, a tidy root contains only directories and relative
  symlinks to blobs. Anything else is a change waiting to be published.
* Blobs are read-only (mode 0444).
* ``.history/conflicts`` and ``.history/quarantine`` hold this computer's
  unfinished business (see `Conflicts`_). They are never uploaded.

On the remote
-------------

The same keys, except that each live path holds a real copy of its current
blob, because an object store has no symlinks::

    /.history.jsonl
    /images/me.jpg                                         copy of the blob
    /images/.history/2026-11/01a2216edb78-5be0a913-me.jpg  the blob
    /files/brunocv.pdf
    /files/.history/2026-12/01a27ba61278-c41d77ab-brunocv.pdf

Blob objects are written once. Live objects are replaced only by copying a
stored blob over them, and removed only by a tombstone. The history object is
replaced only by a history that contains every record of the one it replaces.


Reading the working tree
========================

The working tree is the statement of intent: whatever the two roots contain
is what should be published. A scan compares every live path against the
cache and classifies it. Symlinks are not assumed to be untouched: a write
through a symlink changes the blob it points at.

=====================================  ======================  =========================================
On disk at the live path               Meaning                 Result
=====================================  ======================  =========================================
Symlink to the path's current blob;    Unchanged               Nothing
blob intact
Symlink to the path's current blob;    Edited in place         New version if only this path uses the
blob's bytes differ from its record                            blob; otherwise a conflict (see below)
Symlink to another blob of the root    Reverted or re-pointed  New version reusing that blob
Regular file                           Added or replaced       New version, unless its bytes equal
                                                               the current version's
Symlink to anything else               Added or replaced       The file it resolves to is read as a
                                                               regular file; a dangling link is an error
Nothing; cache says the path is live   Deleted                 Tombstone
Nothing; cache says deleted / unknown  Nothing to do           Nothing
=====================================  ======================  =========================================

Avoiding hashes
---------------

A file is taken to hold a known blob's bytes without hashing when its
``size`` and ``mtime_ns`` equal those in the ``blob`` record. Otherwise it
is hashed. mtime is used rather than ctime because it can be stored in the
history and reapplied to a blob downloaded on another computer; ctime is private
to one filesystem and changes when a file is moved or made read-only.

* Intact blob: ``size`` and ``mtime_ns`` match its record. Checked for every
  blob on every run; it costs one ``stat``.
* A blob that fails the check is hashed. If the sha still matches, only its
  mtime had drifted and it is reset. If not, it was edited in place.
* A regular file whose ``size`` and ``mtime_ns`` match the path's current
  blob record is the same file put back; it is not hashed.

Edited in place
---------------

When a blob's bytes no longer match its sha, the edited file is moved to
quarantine and the original blob is downloaded again and verified. What
becomes of the edited bytes depends on how many live paths link to that
blob:

* one, whose head has not changed on the remote: they are that path's new
  bytes, an intent like any other;
* one, whose head has changed on the remote: a conflict, exactly as for any
  other local change to such a path;
* several: the edit does not say which of those paths it was meant for, so
  each of them becomes a conflict, whatever the remote has done;
* none: they are not a version of anything and stay in quarantine.


One sync
========

.. mermaid::

    flowchart TD
        start([sync]) --> scan[Scan both roots against the cache:<br/>intents = added, replaced, edited in place,<br/>re-pointed, deleted]
        scan --> lock[Acquire the remote lock]
        lock -- held by another computer --> stop([stop: report the holder])
        lock --> dl[Download the remote history and validate it]
        dl --> sup{Does it contain every<br/>record in the cache?}
        sup -- no --> wrong([stop: this cache belongs to another<br/>history; use merge])
        sup -- yes --> fetch[Download blobs this computer lacks, verify sha,<br/>set mtime, chmod 0444; restore damaged blobs;<br/>remove blobs named by scrub records]
        fetch --> tree[For paths with no intent: point the symlink at the<br/>current version, or remove it if tombstoned]
        tree --> conf{Any intent on a path whose head changed<br/>on the remote, or any edited blob<br/>used by several paths?}
        conf -- yes --> hold[Hold those paths: write their candidates<br/>to .history/conflicts and report them]
        hold --> any
        conf -- no --> any{Any other intents?}
        any -- no --> save
        any -- yes --> rows[Build records: mint uuids, prev = current head,<br/>reuse an existing blob when the sha is known]
        rows --> up1[Upload new blobs]
        up1 --> up2[Copy blobs over changed live paths;<br/>delete tombstoned live paths]
        up2 --> chk[Renew the lock, which proves it is still ours]
        chk --> up3[Upload the history = remote history + new records]
        up3 --> local[Move new bytes into .history, chmod 0444,<br/>replace live paths with symlinks]
        local --> save[Write the cache = the remote history]
        save --> unlock[Release the lock]
        unlock --> done([done])

1. **Scan** (offline, before the lock). Classify every live path as in
   `Reading the working tree`_ and hash what needs hashing. The scan is
   against the cache as it stood before the download, which is what makes
   "this path is missing" mean "deleted here" and not "new elsewhere".
2. **Lock.** Take the remote lock or stop. Nothing has been changed yet.
3. **Pull.** Download the remote history. It must contain every record in the
   cache. Download every blob this computer lacks, so that it holds the
   whole history. For each path without a local intent, make the tree match
   the remote's current version.
4. **Hold conflicts.** An intent on a path whose head in the downloaded history
   is not its head in the cache competes with a change published from
   another computer. An in-place edit of a blob that several paths use
   does not say which paths it was for. Both are set aside as in
   `Conflicts`_ and take no further part in this run.
5. **Record.** Turn each remaining intent into records. A new version's
   ``prev`` is the path's head, which is the version the change was made
   against.
6. **Publish**, in an order that makes the history the commit point: new blobs,
   then live paths, then (after renewing the lock) the history.
7. **Settle locally.** Only after the history is published are local files moved
   into ``.history`` and replaced by symlinks, and the cache written.
8. **Unlock.**

The cache therefore never holds a record the remote lacks, and an
interrupted run is repaired by running again:

* stopped before the history upload: the working tree is untouched and the
  intents are found again. Blobs already uploaded are unreferenced and
  harmless; ``verify`` lists them.
* stopped after the history upload: the next pull finds the published versions;
  the files still sitting in the tree match them by size and mtime and are
  moved into place.

Example
-------
Before, with the cache at the state drawn in `Layout`_::

    site/files/brunocv.pdf           regular file      (replaced with a new PDF)
    site/files/cv/2026.pdf           (gone)            (deleted)
    site/images/talks/slide.png      regular file      (new)
    site/images/portrait.jpg         regular file      (a copy of me.jpg)

After::

    site/files/brunocv.pdf           -> .history/2027-02/01a3750ec800-d2b4f6a8-brunocv.pdf
    site/images/talks/slide.png      -> ../.history/2027-02/01a3750ec800-7c19e3b0-talks-slide.png
    site/images/portrait.jpg         -> .history/2026-11/01a2216edb78-5be0a913-me.jpg

    + blob     files   d2b4f6a8..  2027-02/01a3750ec800-d2b4f6a8-brunocv.pdf
    + version  files   brunocv.pdf       sha d2b4f6a8..  prev [01a27ba6..]
    + version  files   cv/2026.pdf       sha null        prev [01a2216f..]
    + blob     images  7c19e3b0..  2027-02/01a3750ec800-7c19e3b0-talks-slide.png
    + version  images  talks/slide.png   sha 7c19e3b0..  prev []
    + version  images  portrait.jpg      sha 5be0a913..  prev []

No blob is stored for ``portrait.jpg``, and none is removed for
``cv/2026.pdf``.

Several computers
-----------------

.. mermaid::

    sequenceDiagram
        participant A as Laptop A
        participant L as Lock
        participant W as Object store
        participant B as Laptop B
        Note over A: replaces files/brunocv.pdf
        A->>L: acquire
        A->>W: get history
        B->>L: acquire
        L-->>B: refused, held by A
        A->>W: put blob, copy to live path, put history
        A->>L: release
        Note over B: adds images/talk.png
        B->>L: acquire
        B->>W: get history, get A's blob
        Note over B: brunocv.pdf now links to A's version
        B->>W: put blob, copy to live path, put history
        B->>L: release


Conflicts
=========

There are three ways for a live path to end up with two candidates. In each
the candidates are labelled by where they come from: a remote's name, or
``local``.

==========================================  ================================
Source                                      Candidates
==========================================  ================================
``sync``: a local intent on a path whose    ``local``: the working tree's
head changed on the remote since this       bytes or deletion. The remote's
computer last synced                        name: its current version.
``sync``: an in-place edit of a blob that   ``local``: the edited bytes. The
several paths use; one conflict per path    remote's name: the bytes as
                                            published.
``merge``: a path with a head in each       The destination's name and the
history                                     source's name: each one's head.
==========================================  ================================

Two candidates with the same bytes, or two deletions, are not a conflict.

On disk
-------

Each root lists its conflicts in ``.history/conflicts``, one entry per
candidate, named ``f"{flattened path}-{candidate}.{ext}"``::

    site/files/.history/conflicts/
    |-- conflicts.json
    |-- brunocv-local.pdf            -> ../../brunocv.pdf
    |-- brunocv-aws.pdf              -> ../2027-02/01a3750ec800-d2b4f6a8-brunocv.pdf
    |-- cv-2026-local.pdf.deleted    empty file: this candidate is a deletion
    `-- cv-2026-aws.pdf              -> ../2026-11/01a2216edb78-9a02c4e1-brunocv.pdf

A candidate is a symlink to its bytes, so it opens like the file itself: a
blob for a published version, the live path for a regular file waiting
there, quarantine for an in-place edit. ``conflicts.json`` records, for each
conflict, its path, its source, the heads it was built from, and which entry
stands for which candidate. The entry names are for the user and are never
parsed; two paths that flatten to the same name get a numeric suffix.

Resolving
---------

Delete the candidates that should not win, so that one is left for each path
being decided, then run ``resolve``. A path with every candidate still
present stays pending. A path with none left is an error, and ``conflicts``
puts its entries back. ``resolve -i`` asks on the terminal instead, one
question per conflict and one checklist of paths per in-place edit, and then
proceeds exactly as if the entries had been deleted.

``resolve`` takes the lock and pulls like a sync. A conflict whose recorded
heads are no longer the heads is rebuilt against the new ones and stays
pending. For the rest:

======================  ================================  ====================
Decision                Records                           Working tree
======================  ================================  ====================
``sync``, ``local``     One version with the local        The local bytes
kept                    bytes, ``prev`` the remote's      become a blob and
                        head.                             the path links to it.
``sync``, the remote    None.                             The local bytes go
kept                                                      to quarantine; the
                                                          path follows the
                                                          remote.
``merge``, either kept  The source's versions of the      The path follows the
                        path, then one merge version      kept candidate.
                        whose ``prev`` lists both heads
                        and whose ``sha`` is the kept
                        candidate's (``null`` for a
                        deletion).
======================  ================================  ====================

While a conflict is pending, ``sync`` leaves its path alone, publishes every
other path as usual, and names the pending conflicts in each run's report.
``merge`` does not start while any conflict is pending.


Merging two histories
=====================

Within one remote the lock keeps history linear, so there is nothing to
merge. Two remotes that each accepted uploads have diverged, and a plain
union of their records is not a valid history. Starting from ``v1`` of a path on
both, with ``v2`` published to one and ``v3`` to the other, the union has
two heads::

    v1 <-- v2        (remote X)
    v1 <-- v3        (remote Y)

``merge`` brings a *source* history into a *destination* remote, under the
destination's lock:

1. **Blobs.** For each source ``blob`` record whose ``(root, sha)`` the
   destination lacks, copy the bytes and add the record unchanged. Where
   both have the bytes, the destination's record stands and the source's
   is not added; versions refer to bytes by sha, so nothing dangles.
2. **Versions and scrubs.** Add every source record the destination lacks,
   except the versions of any path that would then have two heads. uuids
   are globally unique, so this cannot collide.
3. **Honour scrubs.** Blobs named by any ``scrub`` record are destroyed in
   the destination as in `Scrubbing`_.
4. Publish as in a normal sync.
5. **Conflicts.** Each path held back in step 2 becomes a conflict between
   the destination's head and the source's. ``resolve`` adds the held
   versions together with a merge version, so the path has one head again
   and both sides remain in its history.

.. mermaid::

    flowchart RL
        m["merge version<br/>sha of the kept candidate, prev: v2 and v3"] -->|prev| v2["v2 (remote X)"]
        m -->|prev| v3["v3 (remote Y)"]
        v2 -->|prev| v1["v1"]
        v3 -->|prev| v1

A path whose source history is an extension of the destination's (or the
reverse) still has one head and is not a conflict. Merging is idempotent,
and once its conflicts are resolved, merging X into Y then Y into X leaves
both with the same versions; they differ only in which blob file name holds
shared bytes.


Scrubbing
=========

``scrub`` irrecoverably destroys one blob's bytes everywhere this tool can reach.
It exists for bytes that must not stay published, and it is the only
operation that removes anything.

It is deliberately hard to run:

* it takes exactly one full version uuid, with no abbreviations;
* it runs only on an interactive terminal and has no flag that answers its
  questions;
* it prints every version and live path that uses the blob (all of them
  lose it, since the bytes are stored once) and then requires, in turn,
  the uuid typed again, the first 8 characters of the sha, and the sentence
  ``destroy these bytes on the remote and on every computer``;
* it holds the remote lock throughout.

Then, in order:

1. append a ``scrub`` record for ``(root, sha)`` that names the version
   given, and a tombstone for every live path whose current version is that
   blob;
2. destroy the blob object and those live objects on the remote, including
   any stored prior generations and cached copies the backend controls;
3. publish the history;
4. delete the local blob and symlinks.

The ``blob`` and ``version`` records remain, so the history still shows that the
bytes existed, their sha, and the paths they were published at; ``history PATH`` marks
those versions as scrubbed. Every other
computer deletes its copy of the blob on its next sync. Scrubbed bytes
cannot be recorded again in that root. Copies already fetched by third
parties are out of reach.


Backends
========

The core uses two interfaces and nothing else. A backend supplies both.

:py:class:`~safe_static_sync.backends.ObjectStore`

========================  =================================================
``download(key, file)``   Stream an object into a file.
``upload(key, file)``     Stream a file into an object, creating or
                          replacing it. Blobs are created once; the history is
                          replaced on every publish.
``copy(src, dst)``        Server-side copy; publishes a blob at a live path.
``delete(key)``           Remove a live object (tombstones).
``destroy(key)``          Remove an object beyond recovery, with all
                          retained generations and cached copies (``scrub``
                          only).
``stat(key)``             Size of an object, or absent (``verify`` only).
========================  =================================================

Objects move to and from files and are never held in memory. Listing is not
part of the interface: the history names every object. A dry run reaches the remote
through a wrapper that passes reads on and refuses every write.

:py:class:`~safe_static_sync.backends.Lock`

========================  =================================================
``acquire(owner)``        Take the lock for a lease period, or fail and
                          report the current owner and when it took the
                          lock. An expired lease may be taken over.
``renew()``               Start a fresh lease period, or fail if the lease
                          already ran out or was taken over. Called between
                          remote operations once a third of the lease has
                          gone by, so a run of any length keeps the lock,
                          and once more immediately before the history is
                          uploaded, as proof that the lock is still held.
``release()``             Give the lock up.
========================  =================================================

The lease lets a crashed run stop blocking others without manual cleanup.

:py:class:`~safe_static_sync.backends.Infrastructure`

============================  =============================================
``state()``                   Whether the resources behind the store and
                              lock exist: absent, in progress, ready or
                              broken.
``plan(description)``         What ``provision`` would create, rendered for
                              a person to read.
``provision(description)``    Create whatever is missing and leave alone
                              what already matches, so that running it
                              twice is the same as running it once.
``problems()``                What is wrong with the resources, including
                              any setting that decides what the remote
                              costs.
============================  =============================================

Everything needed to create a remote's resources is in its ``remotes`` table, so
the configuration is the only description of the remote. The description passed
in says who provisioned it, from which computer and checkout, when, and for which
roots. It is stored with the resources the first time and kept from then on.
Using a remote whose resources are absent fails with an instruction to provision.

Directory
---------

``type = "directory"`` with a ``path``: a folder on this computer or a mounted
drive. Objects are files under it and the lock is a file beside them. It is
what sandboxes and tests publish to, and works as a plain backup target.

S3 and DynamoDB
---------------

``type = "s3-dynamodb"``, installed with the ``aws`` extra.

* The bucket, the lock table and an IAM policy that allows exactly what syncing
  does are one CloudFormation stack, named after the bucket and rendered from
  the remote's settings. The policy is named after the bucket with ``-sync``
  added, and is attached to nobody.
* Provisioning needs an administrator's credentials. Everything else needs only
  the sync policy.


* Objects are S3 objects under an optional key prefix.
  Blobs are stored with an immutable cache policy; live objects and the history
  with a short one.
* The lock is one item in a DynamoDB table, taken with a conditional write
  (item absent or lease expired) and released with a conditional delete.
* Credentials come from the standard AWS credential chain, never from
  configuration files in the repository.

Cost
----

Staying inside the free tier is a design constraint, not an expectation:

* DynamoDB: one table in provisioned mode at 1 read and 1 write capacity
  unit, holding one item. A sync makes about three requests to it.
* S3: a sync makes one history download, one history upload, and a small constant
  number of requests per *changed* file. Unchanged files cost nothing,
  nothing is ever listed, and a blob is downloaded to a given computer once.
* No other AWS service is required by this package.


Configuration
=============

The configuration is the ``[tool.safe-static-sync]`` table of the nearest
``pyproject.toml`` at or above the current directory, so every command works
from anywhere inside the project. Paths in it are relative to that file.
Every key, with the optional ones showing their defaults::

    [tool.safe-static-sync]
    base = "site"                    # folder holding the roots and the cache
    roots = ["images", "files"]
    history = ".history.jsonl"       # optional
    default-remote = "aws"           # optional when only one remote is defined

    [tool.safe-static-sync.remotes.aws]
    type = "s3-dynamodb"
    bucket = "example-bucket"
    lock-table = "example-lock-table"
    prefix = ""                      # optional
    region = "us-east-1"             # optional; default from the AWS configuration
    lease-seconds = 900              # optional

Each table under ``remotes`` defines one remote. Its key is the remote's
name, which labels its candidates in `Conflicts`_ and is what ``merge``
takes; ``local`` is not allowed. ``type`` chooses the backend, and the other
keys are that backend's: a missing required key or one the backend does not
have is an error as soon as the configuration is read.


Commands
========

=====================  ====================================================
``provision``          Create the resources the remote needs, then check
                       them. Changes nothing when they already exist.
``status``             Offline. Scan and print the intents a sync would
                       publish and the conflicts still pending.
``sync``               Everything in `One sync`_.
``conflicts``          Offline. List pending conflicts and put back any of
                       their entries that are missing.
``resolve [-i]``       Publish the decisions made in ``.history/conflicts``,
                       or ask for them on the terminal with ``-i``.
``history PATH``       Print the history of one live path.
``verify``             Check the history's integrity rules, every local blob's
                       sha, and that every remote object the history names
                       exists with the right size.
``merge SOURCE``       Merge the remote named SOURCE into the configured one.
``scrub UUID``         Destroy one blob's bytes. See `Scrubbing`_.
=====================  ====================================================

``provision``, ``sync``, ``resolve``, ``merge`` and ``scrub`` take ``--dry-run``, which reports
what would happen and changes nothing, here or on the remote. ``verify
--offline`` skips the checks that need the remote. ``--remote NAME`` before the
command uses a remote other than the configured one.

The log
-------

Every run appends to one log file, ``safe-static-sync/safe-static-sync.log`` in
``$XDG_STATE_HOME`` (``~/.local/state`` when that is unset). It records the
command, every call made to the remote, each time the lock is taken, renewed
or released, everything the command printed, and the exit status. The terminal
shows only warnings and errors from it; ``-v`` before the command shows all of
it as the command runs.

A failure the user can act on is one line on stderr and exit status 1. Any
other exception is a bug in this package: it is reported as one, with its
traceback in the log file, and the exit status is 70.


Invariants
==========

* Records are only added to the history, and a published history is only replaced by
  a superset of itself.
* A blob's bytes never change after it is written; any difference from its
  sha is repaired from the remote.
* Every path has exactly one head.
* Every ``sha`` in a version names a blob record in the same root; every
  blob record's file exists on the remote unless a scrub record names it.
* The cache is always a published history.
* Bytes the user put in the working tree are never discarded: they become a
  version, are found identical to one, or are quarantined.
* The tool never settles a conflict. A conflicted path changes only through
  ``resolve``.
"""  # noqa: E501
