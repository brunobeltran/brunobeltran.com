"""safe_static_sync: an append-only, fully versioned static file store.

Purpose
=======

The website doubles as personal static file storage under two public
folders, ``/images`` and ``/files``. It is administered from many computers.
This package lets every computer treat ``site/images`` and ``site/files`` as
ordinary folders: add, edit, rename and delete files there, then run one
command to publish.

Goals
-----

1. **Nothing is lost.** Every version of every file ever published is kept
   forever, on the website and on every computer that syncs. The history of
   any path can be walked from its current version back to its first.
2. **Append-only.** History is a log that only grows. Published content is
   never altered; published log records are never changed or removed.
   (The single, deliberate exception is ``scrub``; see `Scrubbing`_.)
3. **One writer at a time.** A lock held on the remote guarantees that two
   computers cannot publish simultaneously and clobber each other.
4. **Free to run.** Usage stays inside the AWS free tier: on-demand S3 and a
   provisioned DynamoDB table at minimum capacity. See `Cost`_.
5. **Backend-agnostic.** The core speaks to two small abstract interfaces,
   an object store and a lock. S3 with DynamoDB is the first implementation,
   not an assumption.
6. **Public by design.** The log and every old version are served by the
   website like any other file.
7. **Transparent.** The log is a plain text file that can be read, diffed
   and repaired with standard tools.
8. **No dependencies** in the core: standard library only, including the
   UUIDv7 generator (RFC 9562).

Git does not track the contents of the two folders, only a ``.gitkeep``.


Vocabulary
==========

root
    One of the static folders: ``images`` or ``files``.
live path
    Where a file appears to the user and to the web, relative to its root:
    ``posters/aps-2019.pdf`` in root ``files`` is served at
    ``/files/posters/aps-2019.pdf``.
content
    A distinct sequence of bytes within a root, identified by its ``sha``
    (SHA-256, lowercase hex).
blob
    The one stored file that holds a content. Each content is stored once
    per root, however many paths or versions use it.
version
    The statement "at this upload event, this live path became this content"
    (or, for a tombstone, "was deleted"). Identified by its ``uuid``.
uuid
    A UUIDv7 minted for each upload event. Its first 48 bits are Unix
    milliseconds, so uuids sort by time and no separate timestamp is stored.
    Every new uuid is greater than every uuid already in the log. ``ts``
    below means those 48 bits as 12 hex digits, which are also the first 12
    hex digits of the uuid.
log
    ``site/.history.jsonl``: the database. One JSON object per line.
remote
    The deployed website's storage plus its lock, behind the two interfaces
    described in `Backends`_.
cache
    The local copy of the log. It only ever contains records that the remote
    has published.


The log
=======

Format
------

A UTF-8 text file with one JSON object per line, keys sorted, lines sorted
by ``(uuid, kind)``. That ordering is canonical: two logs holding the same
records are byte-for-byte identical, and a normal publish only adds lines at
the end. There are three kinds of record. Records are immutable.

``blob``: a content was stored for the first time. Key: ``(root, sha)``. ::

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
or more for a merge (see `Merging two logs`_). ``sha`` must name a ``blob``
record in the same root, or be ``null``.

``scrub``: a content was destroyed. Key: ``(root, sha)``. See `Scrubbing`_. ::

    {"kind": "scrub", "uuid": "...", "root": "files", "sha": "9a02c4e1..."}

Derived facts
-------------

* *Heads* of a path: its versions that no other version lists in ``prev``.
  A healthy log has exactly one head per path.
* *Current version* of a path: its head. The path is *live* if the head has
  a ``sha`` and *deleted* if the head is a tombstone.
* *History* of a path: follow ``prev`` from the head.

.. code-block:: mermaid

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

Two versions with the same content share one blob: copying, renaming or
reverting a file adds a ``version`` line and stores nothing.

Why a text file
---------------

The data is one small log of a few hundred lines at most. A text log makes
"append-only" literal, gives the canonical bytes that make two copies
directly comparable, holds the list-valued ``prev`` without a join table,
and is readable in a browser. The integrity rules a database engine would
enforce (unique keys, ``sha`` and ``prev`` resolving, one head per path)
are checked every time the log is loaded, and a log that fails is refused.


Layout
======

On each computer
----------------

::

    site/
    |-- .history.jsonl                       the cache of the log (gitignored)
    |-- images/
    |   |-- .gitkeep
    |   |-- me.jpg                           -> .history/2026-11/01a2216edb78-5be0a913-me.jpg
    |   |-- research/
    |   |   `-- parabs.jpg                   -> ../.history/2026-12/01a27ba61278-e07c1d44-research-parabs.jpg
    |   `-- .history/
    |       |-- 2026-11/
    |       |   |-- 01a2216edb78-5be0a913-me.jpg
    |       |   `-- 01a2216edb78-31f9c0d2-research-parabs.jpg     previous content
    |       `-- 2026-12/
    |           `-- 01a27ba61278-e07c1d44-research-parabs.jpg     current content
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
  its content::

      f"{ts}-{sha[:8]}-{'-'.join(path.with_suffix('').parts)}.{ext}"

  ``ts`` is 12 hex digits and the sha prefix 8, so a name is 22 characters
  plus the flattened path. A path with no suffix gets no trailing dot. The
  name is recorded in the ``blob`` record and is never parsed; if a name is
  already taken, a new uuid is minted.
* Outside ``.history``, a tidy root contains only directories and relative
  symlinks to blobs. Anything else is a change waiting to be published.
* Blobs are read-only (mode 0444).

On the remote
-------------

The same keys, except that each live path holds a real copy of its current
content, because a URL cannot be a symlink::

    /.history.jsonl
    /images/me.jpg                                         copy of the blob
    /images/.history/2026-11/01a2216edb78-5be0a913-me.jpg  the blob
    /files/brunocv.pdf
    /files/.history/2026-12/01a27ba61278-c41d77ab-brunocv.pdf

Blob objects are written once. Live objects are replaced only by copying a
stored blob over them, and removed only by a tombstone. The log object is
replaced only by a log that contains every record of the one it replaces.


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
Symlink to the path's current blob;    Edited in place         New version from the edited bytes; the
blob's bytes differ from its record                            original blob is restored (see below)
Symlink to another blob of the root    Reverted or re-pointed  New version reusing that content
Regular file                           Added or replaced       New version, unless its content equals
                                                               the current version's
Symlink to anything else               Added or replaced       The file it resolves to is read as a
                                                               regular file; a dangling link is an error
Nothing; cache says the path is live   Deleted                 Tombstone
Nothing; cache says deleted / unknown  Nothing to do           Nothing
=====================================  ======================  =========================================

Avoiding hashes
---------------

A file is taken to hold a known content without hashing when its ``size``
and ``mtime_ns`` equal those in that content's ``blob`` record. Otherwise it
is hashed. mtime is used rather than ctime because it can be stored in the
log and reapplied to a blob downloaded on another computer; ctime is private
to one filesystem and changes when a file is moved or made read-only.

* Intact blob: ``size`` and ``mtime_ns`` match its record. Checked for every
  blob on every run; it costs one ``stat``.
* A blob that fails the check is hashed. If the sha still matches, only its
  mtime had drifted and it is reset. If not, it was edited in place.
* A regular file whose ``size`` and ``mtime_ns`` match the path's current
  blob record is the same file put back; it is not hashed.

Edited in place
---------------

When a blob's bytes no longer match its sha:

1. the edited bytes are the new content of every live path whose symlink
   points at that blob (the tree shows all of them changed), and are
   recorded as a new version of each;
2. the edited file is moved to its own new blob location;
3. the original blob is downloaded again from the remote and verified.

An altered blob that no live path points at is not a version of anything.
It is moved to ``{root}/.history/quarantine/``, which is never uploaded, and
the original is restored.


One sync
========

.. code-block:: mermaid

    flowchart TD
        start([sync]) --> scan[Scan both roots against the cache:<br/>intents = added, replaced, edited in place,<br/>re-pointed, deleted]
        scan --> lock[Acquire the remote lock]
        lock -- held by another computer --> stop([stop: report the holder])
        lock --> dl[Download the remote log and validate it]
        dl --> sup{Does it contain every<br/>record in the cache?}
        sup -- no --> wrong([stop: this cache belongs to another<br/>history; use merge])
        sup -- yes --> fetch[Download blobs this computer lacks, verify sha,<br/>set mtime, chmod 0444; restore damaged blobs;<br/>remove blobs named by scrub records]
        fetch --> tree[For paths with no intent: point the symlink at the<br/>current version, or remove it if tombstoned]
        tree --> any{Any intents?}
        any -- no --> save
        any -- yes --> rows[Build records: mint uuids, prev = current head,<br/>reuse an existing blob when the sha is known]
        rows --> up1[Upload new blobs]
        up1 --> up2[Copy blobs over changed live paths;<br/>delete tombstoned live paths]
        up2 --> chk[Confirm the lock is still ours]
        chk --> up3[Upload the log = remote log + new records]
        up3 --> local[Move new content into .history, chmod 0444,<br/>replace live paths with symlinks]
        local --> save[Write the cache = the remote log]
        save --> unlock[Release the lock]
        unlock --> done([done])

1. **Scan** (offline, before the lock). Classify every live path as in
   `Reading the working tree`_ and hash what needs hashing. The scan is
   against the cache as it stood before the download, which is what makes
   "this path is missing" mean "deleted here" and not "new elsewhere".
2. **Lock.** Take the remote lock or stop. Nothing has been changed yet.
3. **Pull.** Download the remote log. It must contain every record in the
   cache. Download every blob this computer lacks, so that it holds the
   whole history. For each path without a local intent, make the tree match
   the remote's current version.
4. **Record.** Turn each intent into records. Every new version's ``prev``
   is the path's head in the log just downloaded, so history stays linear
   even when another computer changed the same path since this one last
   synced: the local change is recorded on top and the other version stays
   in the history. Such paths are listed in the run's report.
5. **Publish**, in an order that makes the log the commit point: new blobs,
   then live paths, then (after confirming the lock) the log.
6. **Settle locally.** Only after the log is published are local files moved
   into ``.history`` and replaced by symlinks, and the cache written.
7. **Unlock.**

The cache therefore never holds a record the remote lacks, and an
interrupted run is repaired by running again:

* stopped before the log upload: the working tree is untouched and the
  intents are found again. Blobs already uploaded are unreferenced and
  harmless; ``verify`` lists them.
* stopped after the log upload: the next pull finds the published versions;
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

.. code-block:: mermaid

    sequenceDiagram
        participant A as Laptop A
        participant L as Lock
        participant W as Object store
        participant B as Laptop B
        Note over A: replaces files/brunocv.pdf
        A->>L: acquire
        A->>W: get log
        B->>L: acquire
        L-->>B: refused, held by A
        A->>W: put blob, copy to live path, put log
        A->>L: release
        Note over B: adds images/talk.png
        B->>L: acquire
        B->>W: get log, get A's blob
        Note over B: brunocv.pdf now links to A's version
        B->>W: put blob, copy to live path, put log
        B->>L: release


Merging two logs
================

Within one remote the lock keeps history linear, so there is nothing to
merge. Two remotes that each accepted uploads have diverged, and a plain
union of their records is not a valid log. Starting from ``v1`` of a path on
both, with ``v2`` published to one and ``v3`` to the other, the union has
two heads::

    v1 <-- v2        (remote X)
    v1 <-- v3        (remote Y)

``merge`` brings a *source* log into a *destination* remote, under the
destination's lock:

1. **Blobs.** For each source ``blob`` record whose ``(root, sha)`` the
   destination lacks, copy the bytes and add the record unchanged. Where
   both have the content, the destination's record stands and the source's
   is not added; versions refer to content by sha, so nothing dangles.
2. **Versions and scrubs.** Add every source record the destination lacks.
   uuids are globally unique, so this cannot collide.
3. **Resolve heads.** For each path that now has more than one head, append
   one merge version whose ``prev`` lists all of them and whose ``sha`` is
   that of the head with the greatest uuid, the most recent upload event
   (``null`` if that head is a tombstone). The path has one head again and
   every side remains in its history.
4. **Honour scrubs.** Content named by any ``scrub`` record is destroyed in
   the destination as in `Scrubbing`_.
5. Publish as in a normal sync.

.. code-block:: mermaid

    flowchart RL
        m["merge version<br/>sha of v3, prev: v2 and v3"] -->|prev| v2["v2 (remote X)"]
        m -->|prev| v3["v3 (remote Y, later upload)"]
        v2 -->|prev| v1["v1"]
        v3 -->|prev| v1

A path whose source history is an extension of the destination's (or the
reverse) still has one head and gets no merge version. Merging is
idempotent, and merging X into Y then Y into X leaves both with the same
versions; they differ only in which blob file name holds a shared content.
To prefer the other side's content afterwards, point the live path's symlink
at that blob and sync: it is recorded as an ordinary new version.


Scrubbing
=========

``scrub`` irrecoverably destroys one content everywhere this tool can reach.
It exists for content that must not stay public, and it is the only
operation that removes anything.

It is deliberately hard to run:

* it takes exactly one full version uuid, with no abbreviations;
* it runs only on an interactive terminal and has no flag that answers its
  questions;
* it prints every version and live path that uses the content (all of them
  lose it, since the content is stored once) and then requires, in turn,
  the uuid typed again, the first 8 characters of the sha, and the sentence
  ``destroy this content on the website and on every computer``;
* it holds the remote lock throughout.

Then, in order:

1. append a ``scrub`` record for ``(root, sha)``, and a tombstone for every
   live path whose current version is that content;
2. destroy the blob object and those live objects on the remote, including
   any stored prior generations and cached copies the backend controls;
3. publish the log;
4. delete the local blob and symlinks.

The ``blob`` and ``version`` records remain, so the log still shows that the
content existed, its sha, and the paths it was served at. Every other
computer deletes its copy of the blob on its next sync. A scrubbed content
cannot be recorded again in that root. Copies already fetched by third
parties are out of reach.


Backends
========

The core uses two interfaces and nothing else. A backend supplies both.

``ObjectStore``

=====================  ====================================================
``get(key)``           Read an object.
``put(key, data)``     Create or replace an object. Used for blobs (created
                       once) and the log.
``copy(src, dst)``     Server-side copy; publishes a blob at a live path.
``delete(key)``        Remove a live object (tombstones).
``destroy(key)``       Remove an object beyond recovery, with all retained
                       generations and cached copies (``scrub`` only).
``stat(key)``          Size of an object, or absent (``verify`` only).
=====================  ====================================================

Listing is not part of the interface: the log names every object.

``Lock``

=====================  ====================================================
``acquire(owner)``     Take the lock for a lease period, or fail and report
                       the current owner and when it took the lock. An
                       expired lease may be taken over.
``confirm()``          True if this process still holds an unexpired lease
                       with enough time left to finish. Called immediately
                       before the log is uploaded.
``release()``          Give the lock up.
=====================  ====================================================

The lease lets a crashed run stop blocking others without manual cleanup.

S3 and DynamoDB
---------------

* Objects are S3 objects under an optional key prefix, served by the CDN.
  Blobs are stored with an immutable cache policy; live objects and the log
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
* S3: a sync makes one log download, one log upload, and a small constant
  number of requests per *changed* file. Unchanged files cost nothing,
  nothing is ever listed, and a blob is downloaded to a given computer once.
* No other AWS service is required by this package.


Configuration
=============

In ``pyproject.toml``::

    [tool.safe-static-sync]
    site = "site"                    # folder holding the roots and the cache
    roots = ["images", "files"]
    log = ".history.jsonl"

    [tool.safe-static-sync.backend]
    type = "s3-dynamodb"
    bucket = "example-bucket"
    prefix = ""
    region = "us-east-1"
    lock-table = "example-lock-table"
    lease-seconds = 900

Everything under ``backend`` except ``type`` belongs to the chosen backend.


Commands
========

=====================  ====================================================
``status``             Offline. Scan and print the intents a sync would
                       publish.
``sync``               Everything in `One sync`_.
``log PATH``           Print the history of one live path.
``verify``             Check the log's integrity rules, every local blob's
                       sha, and that every remote object the log names
                       exists with the right size.
``merge SOURCE``       Merge another remote's log into the configured one.
``scrub UUID``         Destroy one content. See `Scrubbing`_.
=====================  ====================================================


Invariants
==========

* Records are only added to the log, and a published log is only replaced by
  a superset of itself.
* A blob's bytes never change after it is written; any difference from its
  sha is repaired from the remote.
* Every path has exactly one head.
* Every ``sha`` in a version names a blob record in the same root; every
  blob record's file exists on the remote unless a scrub record names it.
* The cache is always a published log.
* Bytes the user put in the working tree are never discarded: they become a
  version, are found identical to one, or are quarantined.
"""
