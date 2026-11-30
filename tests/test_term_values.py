from phaneris_cli import term


def test_list_fields_of_linked_records_read_as_rank_record_and_score():
    assert term._value([{"id": "T-019328", "rank": 1, "axis_value": 0.8603}, {"entity_name": "NEOCHORD INC"}]) == "#1 T-019328 (0.86), NEOCHORD INC"
    assert term._value({"value": ["US 1"], "status": "OK"}) == "US 1"
