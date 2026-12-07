from megabooker import net

HTML = '''<a href="/theater?brchNo=1372" title="강남 상세보기">강남</a>
<a href="/theater?brchNo=0028" title="대전신세계아트앤사이언스 상세보기">대전신세계아트앤사이언스</a>
<a href="/theater?brchNo=0029" title="광명AK플라자 상세보기">광명AK플라자</a>
<a href="/theater?brchNo=1351" title="코엑스 상세보기">코엑스</a>
<a href="/theater?brchNo=0081" title="x">픽쳐하우스&#40;휴관&#41;</a>'''


def test_parse_theater_list():
    t = net.parse_theater_list(HTML)
    assert {"brch_no": "0028", "name": "대전신세계아트앤사이언스"} in t
    assert any(x["name"] == "픽쳐하우스(휴관)" for x in t)


def test_fuzzy_match():
    t = net.parse_theater_list(HTML)
    assert net.match_theater("대전신세계", t)[0]["brch_no"] == "0028"
    assert net.match_theater("coex", t)[0] is None
    assert net.match_theater("코엑스", t)[0]["brch_no"] == "1351"
    assert net.match_theater("0029", t)[0]["name"] == "광명AK플라자"
    hit, sugg = net.match_theater("대전신세게", t)              # typo -> suggestion
    assert hit is None and sugg[0]["brch_no"] == "0028"


def test_resolve_raises_with_suggestions():
    import pytest
    cfg = {"theater": {"name": "광명", "brch_no": ""}}
    t = net.parse_theater_list(HTML)
    assert net.resolve_brch_no(cfg, t) == ("0029", "광명AK플라자")
    with pytest.raises(ValueError, match="candidates"):
        net.resolve_brch_no({"theater": {"name": "부산", "brch_no": ""}}, t)


def test_filter_shows():
    import re
    shows = [{"movieNm": "듄: 파트3", "movieEngNm": "Dune", "movieNo": "1", "theabExpoNm": "DOLBY CINEMA [Laser]",
              "theabKindCd": "DBC"},
             {"movieNm": "듄: 파트3", "movieNo": "1", "theabExpoNm": "컴포트 1관", "theabKindCd": "CFT"},
             {"movieNm": "다른 영화", "movieNo": "2", "theabExpoNm": "DOLBY CINEMA", "theabKindCd": "DBC"}]
    got = net.filter_shows(shows, "듄", "", re.compile("DOLBY|DBC", re.I))
    assert len(got) == 1 and got[0]["theabKindCd"] == "DBC"
    assert len(net.filter_shows(shows, "dune", "", None)) == 1
    assert len(net.filter_shows(shows, "", "2", None)) == 1
