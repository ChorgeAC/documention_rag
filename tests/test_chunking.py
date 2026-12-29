from worker.extract import build_chunks, chunk_text


def test_short_text_single_chunk():
    t = "Employees get 20 days of paid annual leave per calendar year."
    assert chunk_text(t) == [t]


def test_long_text_splits_with_overlap():
    para = "Leave policy sentence number one. " * 400
    chunks = chunk_text(para, size=1000, overlap=200)
    assert len(chunks) > 1
    assert all(len(c) <= 1000 for c in chunks)
    assert chunks[1][:50] in chunks[0]  # overlap carries context forward


def test_empty_and_tiny():
    assert chunk_text("   \n\n ") == []
    assert chunk_text("hi") == []


def test_txt_build():
    out = build_chunks("policy.txt", b"Remote work is allowed up to three days a week with manager approval.")
    assert out and out[0]["page"] is None


def test_unsupported():
    import pytest
    with pytest.raises(ValueError):
        build_chunks("a.exe", b"x")


# ---- heading-aware chunking ---------------------------------------------------------------------------------
PAGE_11 = (
    "10 \n \n2.7 Group Health Insurance \nPolicy Statement: \n \nFutran Tech Solutions believes that employees' health "
    "is of utmost priority. \n• Coverage : Group medical insurance up to Rs 300,000 for self, spouse, and children. \n"
    "• Co-Pay : There is no co-pay applicable for the employee \nClick here to view detailed Group Health Insurance Policy \n"
    "2.8 Separation \nPolicy Statement: \n \nThe objective of Exit policy of Futran Tech Solutions is to ensure that "
    "employee separation is managed in a professional manner. \n• Resignation: Employees need to serve notice "
    "(15 days during probation, 60 days post -confirmation), return all assigned assets. \n"
    "• Termination: May occur due to non-performance, misconduct, or restructuring."
)


def test_a_chunk_never_mixes_two_sections():
    chunks = chunk_text(PAGE_11)
    notice = [c for c in chunks if "60 days" in c]
    assert len(notice) == 1
    assert notice[0].startswith("2.8 Separation")            # the answer chunk starts at its own heading ...
    assert "insurance" not in notice[0].lower()               # ... and carries nothing from the section before it
    insurance = [c for c in chunks if "300,000" in c]
    assert len(insurance) == 1 and "Separation" not in insurance[0]


def test_old_behaviour_is_still_available():
    assert len(chunk_text(PAGE_11, by_heading=False)) == 1    # one page-sized chunk, as before


def test_numbers_in_sentences_toc_lines_and_list_items_are_not_headings():
    text = ("1. Policy Statement: the company gives 1.5 days of leave per quarter.\n"
            "2.7 Group Health Insurance .......................... 14\n"
            "Employees get 2.5 Lakhs cover under the plan and may claim it any time during the year.")
    assert len(chunk_text(text)) == 1


def test_markdown_headings_split_sections():
    md = ("# Title\nIntro text that is long enough to be kept as its own chunk of the document.\n"
          "## Leave\nCasual leave is fifteen days a year and sick leave is six days a year per employee.\n"
          "## Travel\nTravel receipts must be submitted within fifteen days of returning to the office.")
    chunks = chunk_text(md)
    assert len(chunks) == 3 and chunks[1].startswith("## Leave") and chunks[2].startswith("## Travel")


def test_long_section_is_still_split_into_overlapping_chunks_inside_the_section():
    body = "Separation policy sentence number one. " * 120
    chunks = chunk_text("2.8 Separation\n" + body + "\n2.9 Re-Hire of Former Employees\nShort section about re-hire rules.")
    assert chunks[0].startswith("2.8 Separation") and chunks[-1].startswith("2.9 Re-Hire")
    assert len(chunks) > 3 and all(len(c) <= 1000 for c in chunks)
