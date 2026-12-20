"""Synthetic FHIR R4 subset. No patient data, network, clinical use or general FHIR validation."""
from flowguard.store import EventStore, KeyReusedWithDifferentPayload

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
    queue = EventStore()
    keys, edges, missing = set(), set(), []
    for resource in resources:
        key = resource["resourceType"] + "/" + resource["id"]
        ack = queue.accept(key, resource)
        if not ack.replayed:
            keys.add(key)
            for name in ("subject", "encounter"):
                if name in resource:
                    edges.add((key, resource[name]["reference"]))
        missing.append(sorted({target for _, target in edges} - keys))
    assert queue.count() == len(keys)
    queue.close()
    return edges, missing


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
    print("Missing references by arrival:", missing)
    print("Reconciled:", sorted(edges))
