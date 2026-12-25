"""README signature snippet and rails key status check.

Runs the python block under "### 4. Signatures" in README.md against a real signed rails record
(tests/fixtures/rails-1-signed-record.json, a leaf in leaves/2026-12-17.json) and checks that
keys/botsrated-rails-1.json is marked active with its public key unchanged.

The snippet imports `cryptography`. When that package is not installed (CI uses the standard library
only), a small stand-in module is injected that verifies Ed25519 through `openssl pkeyutl` and raises on
an invalid signature, like the real library. When `cryptography` is installed, both are exercised.

  python3 -m unittest discover -s tests
"""
import base64, contextlib, gc, hashlib, json, os, re, shutil, subprocess, sys, tempfile, types, unittest, warnings

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEY_PATH = os.path.join(ROOT, "keys", "botsrated-rails-1.json")
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "rails-1-signed-record.json")
LEAVES = os.path.join(ROOT, "leaves", "2026-12-17.json")

EXPECTED_KEY_ID = "botsrated-rails-1"
EXPECTED_PUB_B64 = "f7lIq3MiNSD/Ir06k7K1n9obl3c4vSLybGpJnSjxyog="
EXPECTED_SHA256 = "ca426af740ec551ad957d3cc52dd65214cf7930f5be452a9fdd98cb8996c0846"

# DER prefix of an Ed25519 SubjectPublicKeyInfo; the raw 32-byte key follows it.
ED25519_SPKI_PREFIX = bytes.fromhex("302a300506032b6570032100")

ED25519_MODULE = "cryptography.hazmat.primitives.asymmetric.ed25519"
STUB_MODULES = [
    "cryptography",
    "cryptography.exceptions",
    "cryptography.hazmat",
    "cryptography.hazmat.primitives",
    "cryptography.hazmat.primitives.asymmetric",
    ED25519_MODULE,
]

try:
    import cryptography.hazmat.primitives.asymmetric.ed25519  # noqa: F401
    HAVE_CRYPTOGRAPHY = True
except ImportError:
    HAVE_CRYPTOGRAPHY = False

HAVE_OPENSSL = shutil.which("openssl") is not None


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def readme_snippet():
    with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
        text = f.read()
    start = text.index("### 4. Signatures")
    m = re.search(r"\n### |\n## ", text[start + 1:])
    section = text[start:start + 1 + m.start()] if m else text[start:]
    block = re.search(r"```python\n(.*?)```", section, re.S)
    if block is None:
        raise AssertionError("no python block under '### 4. Signatures' in README.md")
    return block.group(1)


def build_openssl_stub():
    """Minimal stand-in for cryptography's Ed25519PublicKey backed by the openssl CLI."""

    class InvalidSignature(Exception):
        pass

    class Ed25519PublicKey:
        def __init__(self, raw):
            self._raw = raw

        @classmethod
        def from_public_bytes(cls, data):
            data = bytes(data)
            if len(data) != 32:
                raise ValueError("An Ed25519 public key is 32 bytes long")
            return cls(data)

        def verify(self, signature, data):
            signature, data = bytes(signature), bytes(data)
            if len(signature) != 64:
                raise InvalidSignature()
            with tempfile.TemporaryDirectory() as d:
                paths = {}
                for name, content in (("pub.der", ED25519_SPKI_PREFIX + self._raw),
                                      ("sig.bin", signature), ("msg.bin", data)):
                    paths[name] = os.path.join(d, name)
                    with open(paths[name], "wb") as f:
                        f.write(content)
                r = subprocess.run(
                    ["openssl", "pkeyutl", "-verify", "-pubin", "-keyform", "DER", "-rawin",
                     "-inkey", paths["pub.der"], "-sigfile", paths["sig.bin"], "-in", paths["msg.bin"]],
                    capture_output=True)
            if r.returncode != 0:
                raise InvalidSignature()

    mods = {name: types.ModuleType(name) for name in STUB_MODULES}
    mods["cryptography.exceptions"].InvalidSignature = InvalidSignature
    mods[ED25519_MODULE].Ed25519PublicKey = Ed25519PublicKey
    for parent, child in zip(STUB_MODULES, STUB_MODULES[1:]):
        if child != "cryptography.exceptions":
            setattr(mods[parent], child.rsplit(".", 1)[1], mods[child])
    mods["cryptography"].exceptions = mods["cryptography.exceptions"]
    return mods


@contextlib.contextmanager
def stub_cryptography():
    saved = {name: sys.modules.get(name) for name in STUB_MODULES}
    sys.modules.update(build_openssl_stub())
    try:
        yield
    finally:
        for name, mod in saved.items():
            if mod is None:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = mod


def run_snippet(record, backend):
    """Execute the README snippet in a temp dir holding keys/ and record.json. Raises if it fails."""
    code = readme_snippet()
    old_cwd = os.getcwd()
    with tempfile.TemporaryDirectory() as d:
        os.mkdir(os.path.join(d, "keys"))
        shutil.copy(KEY_PATH, os.path.join(d, "keys", "botsrated-rails-1.json"))
        with open(os.path.join(d, "record.json"), "w", encoding="utf-8") as f:
            json.dump(record, f)
        os.chdir(d)
        try:
            ctx = stub_cryptography() if backend == "openssl" else contextlib.nullcontext()
            # The snippet uses bare open() calls; keep their ResourceWarnings out of the test output.
            with ctx, open(os.devnull, "w") as devnull, contextlib.redirect_stdout(devnull), \
                    warnings.catch_warnings():
                warnings.simplefilter("ignore", ResourceWarning)
                try:
                    exec(compile(code, "README.md:### 4. Signatures", "exec"), {"__name__": "__readme__"})
                finally:
                    gc.collect()
        finally:
            os.chdir(old_cwd)


def load_fixture():
    with open(FIXTURE, encoding="utf-8") as f:
        return json.load(f)


BACKENDS = []
if HAVE_CRYPTOGRAPHY:
    BACKENDS.append("cryptography")
if HAVE_OPENSSL:
    BACKENDS.append("openssl")


class TestReadmeSignatureSnippet(unittest.TestCase):
    def assertSnippetFails(self, rec, exc_name):
        for backend in BACKENDS:
            with self.subTest(backend=backend):
                with self.assertRaises(Exception) as cm:
                    run_snippet(rec, backend)
                self.assertEqual(type(cm.exception).__name__, exc_name, repr(cm.exception))

    def setUp(self):
        if not BACKENDS:
            self.skipTest("neither cryptography nor openssl is available")

    def test_snippet_verifies_real_record(self):
        for backend in BACKENDS:
            with self.subTest(backend=backend):
                run_snippet(load_fixture(), backend)

    def test_snippet_rejects_tampered_record(self):
        rec = load_fixture()
        rec["day"] = rec["day"][:-1] + ("8" if rec["day"][-1] != "8" else "9")
        self.assertSnippetFails(rec, "InvalidSignature")

    def test_snippet_rejects_tampered_signature(self):
        rec = load_fixture()
        raw = bytearray(base64.b64decode(rec["sig"]["sig_b64"]))
        raw[0] ^= 1
        rec["sig"]["sig_b64"] = base64.b64encode(bytes(raw)).decode()
        self.assertSnippetFails(rec, "InvalidSignature")

    def test_snippet_rejects_bare_string_sig(self):
        rec = load_fixture()
        rec["sig"] = rec["sig"]["sig_b64"]
        self.assertSnippetFails(rec, "TypeError")

    def test_snippet_rejects_other_key_id(self):
        rec = load_fixture()
        rec["sig"]["key_id"] = "botsrated-prober-1"
        self.assertSnippetFails(rec, "ValueError")


class TestOpensslStub(unittest.TestCase):
    """The stand-in must accept and reject exactly like the real library."""

    def setUp(self):
        if not HAVE_OPENSSL:
            self.skipTest("openssl not available")

    def test_stub_matches_signature_check(self):
        mods = build_openssl_stub()
        Pub = mods[ED25519_MODULE].Ed25519PublicKey
        Invalid = mods["cryptography.exceptions"].InvalidSignature
        rec = load_fixture()
        sig = base64.b64decode(rec.pop("sig")["sig_b64"])
        pub = Pub.from_public_bytes(base64.b64decode(EXPECTED_PUB_B64))
        self.assertIsNone(pub.verify(sig, canonical(rec)))
        with self.assertRaises(Invalid):
            pub.verify(sig, canonical(rec) + b" ")


class TestRailsKeyFile(unittest.TestCase):
    def setUp(self):
        with open(KEY_PATH, encoding="utf-8") as f:
            self.key = json.load(f)

    def test_status_active(self):
        self.assertEqual(self.key["status"], "active")
        for field in ("status", "status_note"):
            self.assertNotIn("not in use yet", self.key.get(field, "").lower(), field)
        self.assertIn("2026-11-30T00:00:00Z", self.key["status_note"])

    def test_key_material_unchanged(self):
        self.assertEqual(self.key["key_id"], EXPECTED_KEY_ID)
        self.assertEqual(self.key["public_key_b64"], EXPECTED_PUB_B64)
        self.assertEqual(self.key["sha256_of_raw_public_key"], EXPECTED_SHA256)
        raw = base64.b64decode(self.key["public_key_b64"])
        self.assertEqual(len(raw), 32)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), EXPECTED_SHA256)

    def test_used_for_has_no_l402(self):
        self.assertNotIn("l402", self.key.get("used_for", "").lower())


class TestFixtureIsAnchored(unittest.TestCase):
    def test_fixture_hash_is_a_leaf(self):
        rec = load_fixture()
        self.assertEqual(rec["sig"]["key_id"], EXPECTED_KEY_ID)
        h = hashlib.sha256(canonical(rec)).hexdigest()
        with open(LEAVES, encoding="utf-8") as f:
            leaves = json.load(f)
        self.assertIn(h, {leaf["h"] for leaf in leaves["leaves"]})


if __name__ == "__main__":
    unittest.main()
