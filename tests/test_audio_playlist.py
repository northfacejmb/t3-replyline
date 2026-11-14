from __future__ import annotations

from replyline.audio import SEG_MAX, playlist


def lines(durations: list[float], complete: bool, qs: str = "c=abc") -> list[str]:
    return playlist(durations, complete, qs).splitlines()


class TestPlaylist:
    def test_vod_when_complete(self) -> None:
        out = lines([2.0, 3.5], True)
        assert "#EXT-X-PLAYLIST-TYPE:VOD" in out
        assert out[-1] == "#EXT-X-ENDLIST"

    def test_event_while_growing_has_no_endlist(self) -> None:
        out = lines([2.0], False)
        assert "#EXT-X-PLAYLIST-TYPE:EVENT" in out
        assert "#EXT-X-ENDLIST" not in out
        assert not any("VOD" in x for x in out)

    def test_header(self) -> None:
        out = lines([], False)
        assert out[:4] == [
            "#EXTM3U",
            "#EXT-X-VERSION:3",
            f"#EXT-X-TARGETDURATION:{int(SEG_MAX) + 1}",
            "#EXT-X-MEDIA-SEQUENCE:0",
        ]
        assert "#EXT-X-START:TIME-OFFSET=0,PRECISE=YES" in out

    def test_segments_listed_in_order_with_query(self) -> None:
        out = lines([1.25, 2.0, 0.5], True, "c=Zz9")
        assert out.count("#EXTINF:1.250,") == 1
        i = out.index("#EXTINF:1.250,")
        assert out[i + 1] == "seg/0.ts?c=Zz9"
        assert out[i + 2 : i + 4] == ["#EXTINF:2.000,", "seg/1.ts?c=Zz9"]
        assert out[i + 4 : i + 6] == ["#EXTINF:0.500,", "seg/2.ts?c=Zz9"]

    def test_empty_complete_is_valid_vod(self) -> None:
        out = lines([], True)
        assert out[-1] == "#EXT-X-ENDLIST"
        assert not any(x.startswith("#EXTINF") for x in out)

    def test_ends_with_newline(self) -> None:
        assert playlist([1.0], True, "c=a").endswith("\n")
