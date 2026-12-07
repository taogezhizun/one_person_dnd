"""Offline candidate checks; never build, run Docker or touch a live save."""

import os
import subprocess
import unittest
from pathlib import Path


DIRECTORY = Path(__file__).resolve().parent


class NasCandidateTests(unittest.TestCase):
    def test_context_is_deny_by_default_and_copies_only_allowlisted_paths(self):
        ignore = (DIRECTORY / "Dockerfile.dockerignore").read_text().splitlines()
        self.assertEqual(ignore[0], "**")
        self.assertEqual({line for line in ignore if line.startswith("!")}, {
            "!pyproject.toml", "!README.md", "!LICENSE", "!THIRD_PARTY_NOTICES.md",
            "!LICENSES/", "!LICENSES/*.txt", "!src/", "!src/one_person_dnd/",
            "!src/one_person_dnd/**", "!deploy/", "!deploy/nas/", "!deploy/nas/entrypoint.sh",
        })
        dockerfile = (DIRECTORY / "Dockerfile").read_text()
        self.assertNotIn("COPY . ", dockerfile)
        self.assertNotIn("pip install -e", dockerfile)
        self.assertIn("COPY src/one_person_dnd/", dockerfile)
        self.assertIn("USER 10001:10001", dockerfile)
        self.assertIn("/healthz", dockerfile)

    def test_entrypoint_missing_secrets_fails_before_starting_python(self):
        result = subprocess.run(["/bin/sh", str(DIRECTORY / "entrypoint.sh")], env={"PATH": os.defpath}, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("DND_PUBLIC_ORIGIN", result.stderr)
        for key in ("DND_AUTH_PASSWORD_HASH", "DND_AUTH_SESSION_SECRET"):
            env = {"PATH": os.defpath, "DND_PUBLIC_ORIGIN": "https://nas.example.invalid", "DND_AUTH_PASSWORD_HASH": "offline-placeholder"}
            env.pop(key, None)
            result = subprocess.run(["/bin/sh", str(DIRECTORY / "entrypoint.sh")], env=env, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(key, result.stderr)

    def test_candidate_topology_has_no_privileged_or_host_access(self):
        compose = (DIRECTORY / "compose.yaml").read_text()
        for unsafe in ("privileged:", "network_mode:", "docker.sock", "cap_add:"):
            self.assertNotIn(unsafe, compose)
        for required in ("platform: linux/amd64", "DND_BIND_HOST:-127.0.0.1", "read_only: true", "no-new-privileges:true", "cpus:", "mem_limit:", "pids_limit:", "max-size:", "max-file:"):
            self.assertIn(required, compose)
        self.assertEqual(compose.count(":?Set"), 3)


if __name__ == "__main__":
    unittest.main()
