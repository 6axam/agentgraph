import unittest

from model_policy import Policy, advise, estimate_work, rough_tokens


class ModelPolicyTests(unittest.TestCase):
    def setUp(self):
        self.work = estimate_work({"instruction": 100, "selected_context": 500, "tool_overhead": 100,
            "safety_margin": 100, "implementation": 200, "tests": 100, "explanation": 50, "retry_margin": 50})
        self.measurements = [{"valid": True, "completed": True, "ttft_seconds": 1,
            "output_tokens": 100, "generation_seconds": 10} for _ in range(3)]
        self.base = {"availability": "available", "zero_cost_verified": True, "max_context": 10000,
            "max_output": 4000, "capabilities": {"tool_calls": True}, "observations": self.measurements}

    def test_dry_run_rejects_unknown_paid_small_and_limited(self):
        models = [
            {**self.base, "id": "fast-small-context", "max_context": 100},
            {**self.base, "id": "slow-large-context"},
            {**self.base, "id": "rate-limited", "availability": "rate_limited"},
            {**self.base, "id": "free-restricted", "max_output": None},
            {**self.base, "id": "paid-capable", "zero_cost_verified": False},
            {**self.base, "id": "invalid-capabilities", "capabilities": {}},
        ]
        result = advise(models, self.work, ["tool_calls"])
        self.assertEqual(result["recommendation"], "slow-large-context")
        self.assertEqual([r["status"] for r in result["results"]].count("eligible"), 1)
        self.assertEqual(result["dispatch"], "disabled")

    def test_unmeasured_and_excessive_time_are_not_selected(self):
        unknown = {**self.base, "id": "unmeasured", "observations": []}
        slow = {**self.base, "id": "slow"}
        result = advise([unknown, slow], self.work, ["tool_calls"], Policy(max_seconds=10))
        self.assertIsNone(result["recommendation"])
        self.assertEqual(result["results"][0]["status"], "unmeasured")
        self.assertEqual(result["results"][1]["status"], "rejected")
        self.assertGreater(rough_tokens("текст"), 0)


if __name__ == "__main__":
    unittest.main()
