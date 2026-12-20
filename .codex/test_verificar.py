"""Testes locais do diagnóstico, sem abrir sessões ou chamar modelos."""

import unittest

from verificar import validate


class ProfileTest(unittest.TestCase):
    def setUp(self):
        self.policy = "| Consulta | `busca` |"
        self.profile = dict(
            name="busca",
            model="gpt-6-luna",
            model_reasoning_effort="high",
            description="Localiza testes.",
            developer_instructions="Procure com rg.",
        )
        self.models = {"gpt-6-luna": {"high", "low"}}
        self.roles = (
            "Available roles:\nbusca: {\nLocaliza testes.\n- `gpt-6-luna` / `high`\n}"
        )

    def check(self):
        validate(self.policy, {"busca": self.profile}, self.models, self.roles)

    def test_valid_profile(self):
        self.check()

    def test_missing_profile(self):
        self.policy += "\n| Revisão | `revisor` |"
        with self.assertRaisesRegex(ValueError, "revisor"):
            self.check()

    def test_wrong_name(self):
        self.profile["name"] = "outra"
        with self.assertRaisesRegex(ValueError, "busca"):
            self.check()

    def test_effort_missing_from_catalog(self):
        self.models["gpt-6-luna"].remove("high")
        with self.assertRaisesRegex(ValueError, "high"):
            self.check()

    def test_effort_loaded_for_other_role(self):
        self.roles = self.roles.replace("high", "low") + "\noutra: {\n`high`\n}"
        with self.assertRaisesRegex(ValueError, "busca"):
            self.check()

    def test_client_without_custom_roles(self):
        self.roles = ""
        with self.assertRaisesRegex(ValueError, "busca"):
            self.check()


if __name__ == "__main__":
    unittest.main()
