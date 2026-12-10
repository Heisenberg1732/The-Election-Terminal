from app.services.ballot_measure_calls import pass_rule_label, registry


def test_label_only_for_more_than_a_simple_majority():
    assert pass_rule_label({'numerator': 3, 'denominator': 5, 'inclusive': True}) == '60% rule'
    assert pass_rule_label({'numerator': 11, 'denominator': 20, 'inclusive': True}) == '55% rule'
    assert pass_rule_label({'numerator': 2, 'denominator': 3, 'inclusive': True}) == '2/3 rule'
    assert pass_rule_label({'numerator': 1, 'denominator': 2, 'inclusive': False}) is None
    assert pass_rule_label({'kind': 'plurality_advisory'}) is None
    assert pass_rule_label(None) is None


def test_reviewed_2026_measures_that_carry_a_label():
    labelled = {(r['state'], r['identifier']): pass_rule_label(r['rule']) for r in registry()['races'].values() if pass_rule_label(r['rule'])}
    assert {labelled[('FL', f'Amendment {n}')] for n in (1, 2, 3)} == {'60% rule'}
    assert {labelled[('CO', f'Amendment {n}')] for n in range(81, 87)} == {'55% rule'}
    assert labelled[('NH', 'Question 1')] == '2/3 rule'
