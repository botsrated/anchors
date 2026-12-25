# BotsRated anchors

Daily Merkle roots over the hashes of BotsRated's signed records, stamped with
[OpenTimestamps](https://opentimestamps.org) (Bitcoin). This repository holds everything needed to check
those roots without trusting BotsRated: the leaf hashes, the day documents, the OpenTimestamps proofs, the
public signing keys and a standalone verifier (`verify.py`, Python standard library only).

What this shows: a record whose hash is in a day's leaves existed no later than that day's commit here and
its Bitcoin timestamp. It does not show that the record's contents are correct.

## Files

- `genesis/` and `days/genesis.json`: a one-time root over every signed record stored before
  2026-11-12 00:00 UTC, split into chunks (`genesis/chunk-NNNNN.json`). Those records are shown to exist as
  of 2026-11-12/13, not on their original dates.
- `days/YYYY-MM-DD.json`: one UTC day, from 2026-11-12 on. It gives `leaf_count`, `merkle_root`, `anchor`
  and `prev_anchor`, which links each day to the one before (the first day links to genesis).
- `leaves/YYYY-MM-DD.json`: that day's leaf hashes, in the order used to build the tree.
- `proofs/<day>.head.json` and `proofs/<day>.head.json.ots`: the stamped bytes (`sha256(head.json) == anchor`)
  and the OpenTimestamps proof for them. A proof starts as pending and is upgraded once Bitcoin confirms.
- `keys/<key_id>.json`: the public half of a BotsRated Ed25519 signing key (see "Signatures" below).
- `log.csv`: one row per day: day, leaf count, root, anchor, previous anchor, commit time.

The same data is served at `https://botsrated.com/v1/anchor` (index), `/v1/anchor/<day>`,
`/v1/anchor/<day>/leaves`, `/v1/anchor/genesis`, `/v1/anchor/genesis/chunks/<n>`,
`/v1/anchor/<day>/head.json` and `/v1/anchor/<day>/anchor.ots`. The copy here, with its git history,
lets you check it independently of botsrated.com.

## Rules (`botsrated-anchor-1`)

- Leaf: sha256 of the record's canonical JSON (keys sorted, no whitespace, `sig` included). Bulk probe
  receipts are covered through the signed daily archive manifest, which lists the sha256 of every archive part.
  Each day document's `rules` field gives the exact list.
- Order: by `(s, id, h)` for a day; genesis by source, then primary key.
- Tree: RFC 6962 Merkle tree hash (`sha256(0x00||leaf)`, `sha256(0x01||left||right)`).
- Anchor: sha256 of canonical JSON `{v, day, leaf_count, merkle_root, prev_anchor}`, which is the sha256 of
  `head.json`.

## How to verify

### 1. Recompute the roots and the chain

```bash
python3 verify.py genesis --local              # recompute every genesis chunk root and the genesis anchor
python3 verify.py 2026-11-12 --local           # recompute one day's root and anchor, check its prev_anchor
python3 verify.py 2026-11-12                   # same, against the live copy on botsrated.com
```

For each day, `verify.py` checks that the leaves are in `(s, id, h)` order, recomputes the Merkle root and
the anchor, compares them with the day document, and checks that `prev_anchor` equals the previous day's
`anchor`. It prints `OK` or `FAIL` with the reason, and exits non-zero on any failure. Pass several days to
check a run of the chain at once.

### 2. Check the Bitcoin timestamp

```bash
pip install opentimestamps-client
sha256sum proofs/2026-11-12.head.json           # must equal the day's "anchor"
ots verify proofs/2026-11-12.head.json.ots      # needs a Bitcoin node; or use: ots info <file>.ots
```

`ots verify` reports the Bitcoin block that commits to `head.json`, which bounds when that day's anchor (and
so every leaf under it) existed. A proof that is still pending shows `PendingAttestation`.

### 3. Check a record you hold

Hash the record's canonical JSON (keys sorted, no whitespace, `sig` included) with sha256 and look for that
hash in the leaves file for the record's day:

```bash
python3 -c 'import hashlib,json,sys; r=json.load(open(sys.argv[1])); print(hashlib.sha256(json.dumps(r,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()).hexdigest())' record.json
grep -c <hash> leaves/2026-11-12.json
```

### 4. Signatures (Ed25519)

`keys/<key_id>.json` holds a raw 32-byte Ed25519 public key (`public_key_b64`), its sha256, the date it was
created and its `status`. The commit that added the file dates the key independently of
botsrated.com. The key document at `https://botsrated.com/.well-known/botsrated-key` remains the main place
to look up keys.

A signed record carries its signature in `sig`, an object with `alg` (`ed25519`), `key_id` (the key that
signed it), `signed` (a description of the signed message) and `sig_b64` (the base64 Ed25519 signature). The
signed message is the canonical JSON of the record with the `sig` field removed (keys sorted, no whitespace),
as stated in the key file's `signs` field. For example, with the `cryptography` package:

```python
import base64, json
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

key = json.load(open("keys/botsrated-rails-1.json"))
rec = json.load(open("record.json"))
sig = rec.pop("sig")
if sig["key_id"] != key["key_id"]:
    raise ValueError("record is signed by %s, not %s" % (sig["key_id"], key["key_id"]))
msg = json.dumps(rec, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(key["public_key_b64"]))
pub.verify(base64.b64decode(sig["sig_b64"]), msg)  # raises InvalidSignature if invalid
print("signature OK")
```

Check the key file's `status` too: `botsrated-rails-1` is `active` from 2026-11-30T00:00:00Z, matching its
`valid_from` in the key document. A record whose `sig` is null is not signed and is covered by the daily root
only.

## Daily Releases

Each finalized UTC day is also published as a GitHub Release tagged `anchor-YYYY-MM-DD`, with that day's
document, leaves, `head.json` and OpenTimestamps proof as they stood at publish time. Asset names are
`{day}.day.json`, `{day}.leaves.json`, `{day}.head.json` and `{day}.head.json.ots`. The Release is published
once, so its tag and assets are locked. Later OpenTimestamps upgrades stay in this repository and are not
added to a Release that is already published.

The assets are attested with `actions/attest-build-provenance` (Sigstore Public Good Instance):

```bash
# after downloading a Release asset
gh attestation verify 2026-11-29.head.json --repo botsrated/anchors
```

The Releases `anchor-2026-11-12` and `anchor-2026-11-13` do not include a separate day-document asset. Their
`DATE.json` asset is the leaves file. The day document is in this repository at `days/DATE.json`. Later
Releases attach all four files under unique names.

GitHub Pages is not enabled on this repository.

## Workflow pins

The `anchor` workflow can write to this repository, so what it runs is pinned:

- `actions/checkout`, `actions/setup-python` and `actions/attest-build-provenance` are pinned to a commit,
  not a moving tag.
- `opentimestamps-client` is pinned to an exact version (`0.8.0`). Its own dependencies are not
  hash-locked yet.
- The commit step adds only `days/`, `leaves/`, `proofs/`, `genesis/` and `log.csv`. A change anywhere else
  is reported as a warning in the run and is not committed.
- `scripts/sync.py` accepts a day name from the index only when it is exactly `YYYY-MM-DD`, before it is
  used in a URL or a file path.

## OFAC list copy (branch `ofac-data`)

The branch [`ofac-data`](https://github.com/botsrated/anchors/tree/ofac-data) holds `sdn-dca.json`, a copy
of the digital currency addresses from the U.S. Treasury OFAC SDN list, with the time it was fetched
(`fetched_at`). It is separate from the anchor data on `main`.
