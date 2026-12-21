"""Synthetic FHIR R4 subset. No patient data, network, clinical use or general FHIR validation."""
from tempfile import TemporaryDirectory
from pathlib import Path

from flowguard.store import KeyReusedWithDifferentPayload
from flowguard.reconcile import ReferenceStore

patient = {"resourceType": "Patient", "id": "synthetic"}
subject = {"reference": "Patient/synthetic"}
visit = {"resourceType": "Encounter", "id": "visit", "status": "finished",
         "class": {"system": "http://terminology.hl7.org/CodeSystem/v3-ActCode", "code": "AMB"},
         "subject": subject}
observation = {"resourceType": "Observation", "id": "sample", "status": "final",
               "code": {"text": "synthetic measurement"}, "subject": subject,
               "encounter": {"reference": "Encounter/visit"}}
expected = {("Observation/sample", "Patient/synthetic"),
            ("Observation/sample", "Encounter/visit"),
            ("Encounter/visit", "Patient/synthetic")}


def replay(resources):
    missing = []
    with TemporaryDirectory() as tmp:
        path = str(Path(tmp) / "synthetic.sqlite")
        for resource in resources:
            # Reopen after every delivery to rule out in-memory-only state.
            queue = ReferenceStore(path)
            try:
                queue.ingest(resource)
                missing.append(sorted({target for _, target in queue.links(unresolved=True)}))
            finally:
                queue.close()
        queue = ReferenceStore(path)
        try:
            assert queue.count() == 3
            return queue.links(), missing
        finally:
            queue.close()


if __name__ == "__main__":
    sequence = [observation, observation, visit, patient]
    edges, missing = replay(sequence * 2)
    assert missing[0] == missing[1] == ["Encounter/visit", "Patient/synthetic"]
    assert missing[2] == ["Patient/synthetic"]
    assert not any(missing[3:])
    assert edges == expected == replay(reversed(sequence))[0]
    try:
        replay([observation, dict(observation, status="amended")])
    except KeyReusedWithDifferentPayload:
        print("Conflicting version rejected. Immutable fixture, no update semantics.")
    else:
        raise AssertionError("conflicting duplicate accepted")
    for invalid in ("Patient/wrong/extra", "https://invalid.example/Patient/1", "Encounter/visit"):
        try:
            replay([dict(observation, subject={"reference": invalid})])
        except ValueError:
            continue
        raise AssertionError("invalid target accepted")
    print("Missing references by arrival:", missing)
    print("Reconciled:", sorted(edges))
