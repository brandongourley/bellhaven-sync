from normalize import name_similarity, normalize_street, normalize_zip, same_value


def test_street_and_direction_spellings_compare_equal():
    assert normalize_street("1250 NW Franklin Street") == normalize_street("1250 Northwest Franklin St")
    assert normalize_street("199 Barks Rd W") == normalize_street("199 Barks Road West")
    assert normalize_street("4850 N.W. Sylvania Ave.") == normalize_street("4850 Northwest Sylvania Avenue")
    assert normalize_street("3313 Wilmington Pk") == normalize_street("3313 Wilmington Pike")


def test_suite_spellings_compare_equal():
    expected = "100 main st ste 4"
    assert normalize_street("100 Main Street, Suite 4") == expected
    assert normalize_street("100 Main St Ste. 4") == expected
    assert normalize_street("100 Main St #4") == expected


def test_saint_is_not_turned_into_street():
    assert normalize_street("45 St Lawrence Dr") == "45 st lawrence dr"
    assert normalize_street("45 Saint Lawrence Drive") == "45 st lawrence dr"


def test_case_punctuation_and_spacing_are_ignored():
    assert normalize_street("  2210  SALEM AVE. ") == normalize_street("2210 Salem Ave")


def test_different_streets_stay_different():
    assert normalize_street("3156 W Prospect Rd") != normalize_street("PO Box 517")
    assert normalize_street("118 Union Square Dr") != normalize_street("240 Market St")


def test_zip_is_cut_to_five_digits():
    assert normalize_zip("45840-1234") == "45840"
    assert normalize_zip("458401234") == "45840"
    assert normalize_zip(" 45840 ") == "45840"
    assert normalize_zip(None) == ""


def test_names_ignore_formatting_but_not_words():
    assert same_value("name", "The Arbors at Bellhaven - Dayton", "the arbors at bellhaven dayton")
    assert same_value("name", "Rehab & Nursing", "Rehab and Nursing")
    assert not same_value("name", "Bellhaven Rehab and Nursing", "Bellhaven Rehabilitation & Nursing")
    assert not same_value("name", "Riverbend Manor Care Center", "Bellhaven of Chagrin Falls")


def test_address_fields_compare_after_normalizing():
    assert same_value("billing_street", "980 West Michigan Avenue", "980 W Michigan Ave")
    assert same_value("billing_zip", "45662-0001", "45662")
    assert not same_value("billing_zip", "45626", "45662")  # Portsmouth's transposed zip
    assert same_value("phone", "(614) 555-7729", "614.555.7729")


def test_name_similarity_ignores_word_order():
    assert name_similarity("Bellhaven Dayton Arbors", "Arbors Bellhaven Dayton") == 100
    assert name_similarity("Amberly Manor", "Willowbrook Gardens") < 50
