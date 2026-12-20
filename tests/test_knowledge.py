from efood_sklavenitis.knowledge import KnowledgeBase, KnowledgeEntry, normalize


def test_normalize_strips_accents_and_final_sigma():
    assert normalize("Πίττες ΣΟΥΒΛΑΚΙΏΝ") == "πιττεσ σουβλακιων"


def test_upsert_persists_and_replaces_same_term(tmp_path):
    path = tmp_path / "kb.json"
    kb = KnowledgeBase(path)
    kb.upsert(KnowledgeEntry(term="Πίττες σουβλακιών", instruction="first"))
    kb.upsert(KnowledgeEntry(term="πίττες ΣΟΥΒΛΑΚΙΩΝ", instruction="second", product_code="IT_1"))

    reloaded = KnowledgeBase(path)
    [entry] = reloaded.all()
    assert entry.instruction == "second"
    assert entry.product_code == "IT_1"


def test_match_handles_inflection(tmp_path):
    kb = KnowledgeBase(tmp_path / "kb.json")
    kb.upsert(KnowledgeEntry(term="Πίττες σουβλακιών", instruction="x"))
    kb.upsert(KnowledgeEntry(term="βάζο μέλι", instruction="y"))
    assert [e.instruction for e in kb.match("πίττες για σουβλάκια")] == ["x"]
    assert kb.match("φρυγανιές") == []


def test_delete(tmp_path):
    kb = KnowledgeBase(tmp_path / "kb.json")
    kb.upsert(KnowledgeEntry(term="μέλι", instruction="y"))
    assert kb.delete("ΜΈΛΙ")
    assert not kb.delete("μέλι")
    assert KnowledgeBase(tmp_path / "kb.json").all() == []
