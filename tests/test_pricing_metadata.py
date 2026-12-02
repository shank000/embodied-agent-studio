import json
import unittest
from unittest.mock import patch
from urllib.parse import quote

from server import pricing_metadata as prices


def settings(model="research-v1", **changes):
    return {"provider": "compatible", "base_url": "https://service.example/tenant/a/v1",
            "api_key": "fake-a-unit-test-only", "model": model, **changes}


def endpoint(config):
    base = config["base_url"].rstrip("/")
    if config["provider"] == "anthropic" and not base.endswith("/v1"):
        base += "/v1"
    return base + "/models/" + quote(config["model"], safe="")


def tariff(**changes):
    return {"currency": "USD", "unit": "per_1m_tokens", "input": 3, "output": 9, **changes}


def publish(config, pricing=None, *, response_url=None, **details):
    metadata = {"id": config["model"], "pricing": tariff() if pricing is None else pricing, **details}
    return prices.observe(config, metadata, response_url=response_url or endpoint(config))


class MetadataPriceTests(unittest.TestCase):
    def setUp(self):
        prices._entries.clear()
        self.config = settings()

    def test_quote_carries_source_scope_and_exact_units(self):
        row = publish(self.config, {"unit": "USD/token", "prompt": "0.000003",
                                   "completion": "9e-6", "input_cache_read": "7.5e-7"})
        self.assertEqual((row["provider"], row["price_origin"], row["source_protocol"]),
                         ("service_metadata", "service_model_metadata", "openai_compatible"))
        self.assertEqual((row["input_per_million"], row["output_per_million"], row["cached_input_per_million"]),
                         (3, 9, 0.75))
        self.assertEqual((row["currency"], row["source_url"], row["source_model"], row["basis"]),
                         ("USD", endpoint(self.config), "research-v1", "recorded_snapshot"))
        self.assertTrue(row["cache_discount_known"])
        self.assertFalse(row["no_cache_discount"])
        self.assertEqual(prices.lookup(self.config, basis="current_price_estimate")["basis"], "current_price_estimate")

    def test_explicit_rmb_and_field_specific_denominators(self):
        row = publish(self.config, {"currency": "cny", "input_price_per_token": ".0000025",
                                   "output_cost_per_million": "12", "cache_read_per_1m_tokens": ".25"})
        self.assertEqual((row["currency"], row["input_per_million"], row["output_per_million"],
                          row["cached_input_per_million"]), ("CNY", 2.5, 12, 0.25))
        row = publish(self.config, {"unit": "CNY per 1 million tokens", "text": {"input_price": 10, "output_price": 20}})
        self.assertEqual(row["input_per_million"], 10)

    def test_cache_income_requires_explicit_policy_or_exact_price(self):
        for controls in ({"cache_discount": False}, {"no_cache_discount": True}, {"cache_pricing": "same_as_input"},
                         {"cached_input": 3}):
            with self.subTest(controls=controls):
                row = publish(self.config, tariff(**controls))
                self.assertTrue(row["no_cache_discount"])
                self.assertEqual(row["cached_input_per_million"], 3)
        row = publish(self.config)
        self.assertFalse(row["cache_discount_known"])
        self.assertNotIn("cached_input_per_million", row)
        row = publish(self.config, tariff(cache_pricing="discounted"))
        self.assertTrue(row["cache_discount_known"])
        self.assertNotIn("cached_input_per_million", row)

    def test_free_requires_explicit_zero_and_no_guess_for_bad_amount(self):
        row = publish(self.config, tariff(input=0, output="0", cache_read=0))
        self.assertEqual((row["input_per_million"], row["output_per_million"], row["cached_input_per_million"]),
                         (0, 0, 0))
        for value in (None, -1, "free", False, float("nan"), float("inf"), "1e-900", "1e999",
                      "0.1234567890123456789", "1,000", {}, []):
            with self.subTest(value=value):
                self.assertIsNone(publish(self.config, tariff(input=value)))
        self.assertIsNone(publish(self.config, {"currency": "USD", "unit": "per_token", "input": 0}))

    def test_currency_unit_and_conflict_validation(self):
        for data in ({"unit": "per_token", "input": 1, "output": 2},
                     {"currency": "USD", "input": 1, "output": 2},
                     tariff(currency="EUR"), tariff(unit="per_1k_tokens"),
                     tariff(pricing_unit="per_token"), tariff(currency="USD", unit="CNY/token"),
                     tariff(output_per_token=2), tariff(prompt=4),
                     tariff(text={"prompt": 4}), tariff(text={"input": 999}),
                     tariff(cache_discount="false"), tariff(no_cache_discount=False, cached_input=3),
                     tariff(no_cache_discount=True, cached_input=2), tariff(cache_discount=True, cache_pricing="no_discount")):
            with self.subTest(data=data):
                self.assertIsNone(publish(self.config, data))

    def test_other_modalities_and_surcharges_withhold_whole_call_quote(self):
        for column in ("image", "audio_input", "video", "per_request", "internal_reasoning", "web_search", "tool"):
            with self.subTest(column=column):
                self.assertIsNotNone(publish(self.config, tariff(**{column: "0"})))
                self.assertIsNone(publish(self.config, tariff(**{column: "0.01"})))
        for data in (tariff(service_tier="batch"), tariff(modality="image"), tariff(steps=[1, 2]),
                     tariff(mysterious_price=0), tariff(text={"image_output": {"unit": "image", "price": 3}})):
            with self.subTest(data=data):
                self.assertIsNone(publish(self.config, data))

    def test_only_exact_model_retrieve_url_and_no_query_userinfo_or_redirect_destination(self):
        correct = endpoint(self.config)
        variants = [correct.replace("a/v1", "b/v1"), correct.replace("service.example", "service.example.evil"),
                    correct.replace("https:", "http:"), correct.replace("service.example", "x@service.example"),
                    correct.replace("service.example", "service.example:8443"), correct + "/", correct + "?foo=1",
                    correct + "#section", correct.replace("/models/", "/v2/models/"),
                    correct.rsplit("/", 1)[0], correct + "1", correct.replace("/tenant/", "/tenant/../tenant/")]
        for url in variants:
            with self.subTest(url=url):
                self.assertIsNone(publish(self.config, response_url=url))
        self.assertIsNotNone(publish(self.config, response_url=correct.replace("service.example", "SERVICE.EXAMPLE:443")))
        self.assertEqual(prices.lookup(self.config)["source_url"], correct)

    def test_tenant_provider_credential_and_port_isolation(self):
        publish(self.config)
        for changes in ({"api_key": "fake-other"}, {"api_key": ""}, {"provider": "openai"},
                        {"base_url": self.config["base_url"].replace("/a/", "/b/")},
                        {"base_url": self.config["base_url"].replace("/a/", "/A/")},
                        {"base_url": self.config["base_url"].replace(".example", ".example:8443")}):
            with self.subTest(changes=changes):
                other = {**self.config, **changes}
                self.assertIsNone(prices.lookup(other))
                self.assertNotEqual(prices.discovery_key(self.config), prices.discovery_key(other))
        no_key = settings(api_key="")
        publish(no_key, tariff(input=17))
        self.assertEqual(prices.lookup(self.config)["input_per_million"], 3)
        self.assertEqual(prices.lookup(no_key)["input_per_million"], 17)

    def test_alias_must_be_explicit_and_self_service_url_cannot_be_overridden(self):
        aliased = settings(model="tenant-model")
        self.assertIsNone(publish(aliased, id="vendor/model"))
        row = publish(aliased, id="vendor/model", aliases=["tenant-model", "another-tag"],
                      source_url="https://unverified.example/prices", arbitrary={"private": "abc"})
        self.assertEqual(row["source_model"], "vendor/model")
        self.assertEqual(row["source_url"], endpoint(aliased))
        self.assertIsNotNone(prices.lookup(settings(model="another-tag")))
        self.assertIsNone(prices.lookup(settings(model="MODEL")))
        scoped = settings(model="vendor/model")
        self.assertIsNone(publish(scoped, response_url=endpoint(scoped).replace("%2F", "/")))
        self.assertIsNotNone(publish(scoped))
        self.assertIsNone(prices.lookup(aliased), "fresh canonical response no longer declares that alias")

    def test_withdrawal_and_alias_collision(self):
        publish(settings("A"), aliases=["shared"])
        publish(settings("B"), aliases=["shared"])
        self.assertIsNone(prices.lookup(settings("shared")))
        self.assertIsNotNone(prices.lookup(settings("B")))
        self.assertIsNone(publish(settings("A"), {}))
        self.assertEqual(prices.lookup(settings("shared"))["source_model"], "B")

    def test_max_age_eviction_and_copies(self):
        with patch.object(prices, "MAX_MODELS", 2), patch.object(prices.time, "monotonic") as elapsed:
            elapsed.return_value = 100
            publish(settings("first"))
            publish(settings("second"))
            third = publish(settings("third"))
            self.assertIsNone(prices.lookup(settings("first")))
            third["output_per_million"] = 700
            self.assertEqual(prices.lookup(settings("third"))["output_per_million"], 9)
            elapsed.return_value = 100 + prices.TTL_SECONDS
            self.assertIsNone(prices.lookup(settings("third")))

    def test_secrets_and_malformed_metadata_are_never_retained(self):
        key = self.config["api_key"]
        self.assertIsNone(publish(self.config, aliases=[key]))
        self.assertIsNone(publish(self.config, aliases=["prefix-" + key]))
        self.assertIsNone(prices.discovery_key(settings(base_url=self.config["base_url"] + "/" + key)))
        for args in ({"id": 3}, {"aliases": "X"}, {"aliases": [None]}, {"aliases": ["a/../b"]},
                     {"data": [{"id": "research-v1"}]}, {"models": []}, {"aliases": ["x"] * 65}):
            with self.subTest(args=args):
                self.assertIsNone(publish(self.config, **args))
        publish(self.config, notes=key)
        self.assertNotIn(key, repr(prices._entries))
        self.assertNotIn(key, json.dumps(prices.lookup(self.config)))

    def test_http_only_loopback_and_no_ambiguous_base(self):
        for url in ("http://service.example", "https://service.example/a%2fb", "https://service.example/a%255cb",
                    "https://user:pass@somewhere.example", "https://service.example?t=secret", "mailto:a"):
            with self.subTest(url=url):
                self.assertIsNone(prices.discovery_key(settings(base_url=url)))
        for url in ("http://[::1]:8989/tenant", "http://127.0.0.1:8880/a/v1", "http://localhost"):
            with self.subTest(url=url):
                self.assertIsNotNone(publish(settings(base_url=url, api_key="")))
        self.assertIsNone(prices.discovery_key(settings(provider="codex")))
        self.assertIsNone(prices.discovery_key(settings(provider=[])))

    def test_messages_endpoint_and_protocol(self):
        config = settings(provider="anthropic", base_url="https://service.example/anthropic")
        row = publish(config)
        self.assertEqual((row["source_protocol"], row["source_url"]),
                         ("messages", "https://service.example/anthropic/v1/models/research-v1"))


if __name__ == "__main__":
    unittest.main()
