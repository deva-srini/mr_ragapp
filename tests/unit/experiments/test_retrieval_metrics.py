from experiments.metrics import paired_bootstrap, quote_found, reciprocal_rank


def test_quote_found_ignores_case_punctuation_and_line_breaks() -> None:
    text = "There are three principal ways\nby which we fight disease germs: first, ..."
    assert quote_found("There are three principal ways by which we fight disease germs", [text])


def test_quote_found_absorbs_small_ocr_differences_but_not_other_sentences() -> None:
    ocr = "the air we breathe out contains a great deal of carbon dioxid and little oxygen"
    assert quote_found("contains a great deal of carbon dioxide and little oxygen", [ocr])
    assert not quote_found("germs grow fast in dark and damp places", [ocr])


def test_reciprocal_rank() -> None:
    assert reciprocal_rank([False, True, True]) == 0.5
    assert reciprocal_rank([False, False]) == 0.0


def test_paired_bootstrap_interval_excludes_zero_only_for_a_real_difference() -> None:
    better = [1.0] * 40 + [0.0] * 10
    worse = [0.0] * 50
    mean, low, _ = paired_bootstrap(better, worse)
    assert mean == 0.8 and low > 0

    _, low, high = paired_bootstrap([1.0, 0.0] * 25, [0.0, 1.0] * 25)
    assert low < 0 < high
