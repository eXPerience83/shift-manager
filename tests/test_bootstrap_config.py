"""Synthetic, dependency-free bootstrap contract tests."""

import unittest

from shift_manager.bootstrap_config import ConfigurationError, load_config


class BootstrapConfigTests(unittest.TestCase):
    def setUp(self):
        self.env = {
            "SHIFT_MANAGER_SECRET_KEY": "synthetic-test-only-key-" * 3,
            "SHIFT_MANAGER_ALLOWED_HOSTS": "localhost, test.example.invalid, [::1]",
            "SHIFT_MANAGER_DB_NAME": "test_db",
            "SHIFT_MANAGER_DB_USER": "test_user",
            "SHIFT_MANAGER_DB_PASSWORD": "synthetic-test-only-password",
            "SHIFT_MANAGER_DB_HOST": "db",
            "SHIFT_MANAGER_DB_PORT": "5432",
        }

    def test_valid_config(self):
        config = load_config(self.env)
        self.assertEqual(config.allowed_hosts, ("localhost", "test.example.invalid", "[::1]"))
        self.assertEqual(config.db_port, 5432)
        self.assertEqual(config.db_password, self.env["SHIFT_MANAGER_DB_PASSWORD"])
        self.assertNotIn(config.db_password, repr(config))
        self.assertNotIn(config.secret_key, repr(config))

    def test_missing_or_blank_every_setting(self):
        for name in self.env:
            for value in (None, "", " "):
                with self.subTest(name=name, value=value):
                    env = dict(self.env)
                    if value is None:
                        del env[name]
                    else:
                        env[name] = value
                    with self.assertRaisesRegex(ConfigurationError, name):
                        load_config(env)

    def test_reject_wildcards_urls_and_ports_in_allowed_hosts(self):
        for value in (
            "*",
            ".example.invalid",
            "https://example.invalid",
            "localhost:8000",
            "localhost,",
            "localhost,LOCALHOST",
            "[invalid]",
            "[fe80::1%eth0]",
        ):
            with self.subTest(value=value), self.assertRaises(ConfigurationError):
                load_config(dict(self.env, SHIFT_MANAGER_ALLOWED_HOSTS=value))

    def test_reject_invalid_db_ports(self):
        for value in ("0", "65536", "-1", "5.5", " 5432", "9" * 5000):
            with self.subTest(value=value), self.assertRaises(ConfigurationError):
                load_config(dict(self.env, SHIFT_MANAGER_DB_PORT=value))

    def test_reject_invalid_db_endpoints(self):
        for value in ("/var/run/postgresql", "db,remote", "postgresql://db", "db:5432"):
            with self.subTest(value=value), self.assertRaises(ConfigurationError):
                load_config(dict(self.env, SHIFT_MANAGER_DB_HOST=value))

    def test_errors_do_not_include_secret_values(self):
        for name, value in (
            ("SHIFT_MANAGER_SECRET_KEY", "short-secret"),
            ("SHIFT_MANAGER_DB_PASSWORD", "secret\nvalue"),
        ):
            with self.subTest(name=name):
                with self.assertRaises(ConfigurationError) as error:
                    load_config(dict(self.env, **{name: value}))
                self.assertNotIn(value, str(error.exception))


if __name__ == "__main__":
    unittest.main()
