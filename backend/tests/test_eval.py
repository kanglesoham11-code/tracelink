import time

from app.evalharness import run_evaluation


def test_evaluation_harness_reports_real_measurements(seeded):
    report = run_evaluation(sample_size=12)
    assert report["detection"]["recall"] >= 0.95
    assert report["detection"]["precision"] >= 0.9
    assert report["tenant_leak"]["leaks"] == 0
    assert report["tenant_leak"]["attempts"] > 0
    assert report["configs"]["C"]["scored"] > 0
    assert report["configs"]["C"]["root_cause_accuracy"] is not None
    assert report["configs"]["C"]["unsupported_claim_rate"] == 0.0
    assert report["configs"]["B"]["unsupported_claim_rate"] >= 0.0
    assert isinstance(report["thresholds"], list)


def test_eval_run_is_async_and_reports_progress(client, analyst_token, monkeypatch):
    """The API must return a job immediately and expose real progress, not hold the request."""
    from app import main as main_module

    seen: dict = {}

    def fake_run_evaluation(**kwargs):
        kwargs["progress"]("C", 1, 2)
        seen.update(kwargs)
        return {"detection": {"recall": 1.0}, "configs": {"C": {"root_cause_accuracy": 1.0}}}

    monkeypatch.setattr("app.evalharness.run_evaluation", fake_run_evaluation)
    main_module._EVAL_JOB.update(status="idle", error=None)
    headers = {"Authorization": f"Bearer {analyst_token}"}
    response = client.post("/api/eval/run?sample=10&groq_limit=1", headers=headers)
    assert response.status_code == 202
    assert response.json()["status"] in ("running", "done")

    status = response.json()
    for _ in range(100):
        status = client.get("/api/eval/status", headers=headers).json()
        if status["status"] != "running":
            break
        time.sleep(0.05)
    assert status["status"] == "done"
    assert seen["sample_size"] == 10 and seen["groq_limit"] == 1
