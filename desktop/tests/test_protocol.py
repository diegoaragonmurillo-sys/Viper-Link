"""Unit tests for ViperLink Protocol v1."""

from __future__ import annotations

import struct

import pytest

from viperlink.config import MAX_PAYLOAD_BYTES, PROTOCOL_VERSION
from viperlink.protocol import (
    CODEC_H264,
    CODEC_JPEG,
    FRAME_HEADER_FORMAT,
    FRAME_HEADER_SIZE,
    FRAME_MAGIC,
    ProtocolError,
    build_error,
    build_hello,
    build_ping,
    build_pong,
    build_qr_uri,
    build_set_quality,
    build_welcome,
    decode_json_message,
    encode_json_message,
    is_allowed_lan_ip,
    pack_frame,
    parse_hello,
    parse_ping,
    parse_qr_uri,
    parse_set_quality,
    unpack_frame,
)
from viperlink.config import QUALITY_PROFILES


class TestBinaryFrameProtocol:
    def test_header_size_is_20_bytes(self) -> None:
        assert FRAME_HEADER_SIZE == 20
        assert struct.calcsize(FRAME_HEADER_FORMAT) == 20

    def test_pack_and_unpack_roundtrip(self) -> None:
        payload = b"\xff\xd8\xff\xe0TESTJPEG\xff\xd9"
        packet_bytes = pack_frame(
            codec_id=CODEC_JPEG,
            seq=42,
            capture_ts_ms=1234567890123,
            width=1280,
            height=720,
            payload=payload,
        )
        assert len(packet_bytes) == 20 + len(payload)
        assert packet_bytes[:2] == FRAME_MAGIC
        assert packet_bytes[2] == PROTOCOL_VERSION
        assert packet_bytes[3] == CODEC_JPEG
        # Verify Big-Endian seq field.
        assert struct.unpack("!I", packet_bytes[4:8])[0] == 42

        decoded = unpack_frame(packet_bytes)
        assert decoded.header.magic == b"VL"
        assert decoded.header.version == 1
        assert decoded.header.codec_id == CODEC_JPEG
        assert decoded.header.seq == 42
        assert decoded.header.capture_ts_ms == 1234567890123
        assert decoded.header.width == 1280
        assert decoded.header.height == 720
        assert decoded.payload == payload

    def test_rejects_short_packet(self) -> None:
        with pytest.raises(ProtocolError):
            unpack_frame(b"VL\x01\x01")
        # Exactly 20 bytes with empty payload must also be rejected.
        empty_header = struct.pack(
            FRAME_HEADER_FORMAT, b"VL", 1, CODEC_JPEG, 1, 100, 100, 100
        )
        with pytest.raises(ProtocolError):
            unpack_frame(empty_header)

    def test_rejects_invalid_magic(self) -> None:
        bad = struct.pack(
            FRAME_HEADER_FORMAT, b"XX", 1, CODEC_JPEG, 1, 100, 100, 100
        ) + b"abc"
        with pytest.raises(ProtocolError, match="magic"):
            unpack_frame(bad)

    def test_rejects_unsupported_version(self) -> None:
        bad = struct.pack(
            FRAME_HEADER_FORMAT, b"VL", 2, CODEC_JPEG, 1, 100, 100, 100
        ) + b"abc"
        with pytest.raises(ProtocolError, match="version"):
            unpack_frame(bad)

    def test_rejects_unsupported_codec(self) -> None:
        bad = struct.pack(
            FRAME_HEADER_FORMAT, b"VL", 1, CODEC_H264, 1, 100, 100, 100
        ) + b"abc"
        with pytest.raises(ProtocolError, match="codec"):
            unpack_frame(bad)

    def test_rejects_zero_dimensions_and_seq(self) -> None:
        bad_seq = struct.pack(
            FRAME_HEADER_FORMAT, b"VL", 1, CODEC_JPEG, 0, 100, 100, 100
        ) + b"abc"
        with pytest.raises(ProtocolError, match="seq"):
            unpack_frame(bad_seq)

        bad_dim = struct.pack(
            FRAME_HEADER_FORMAT, b"VL", 1, CODEC_JPEG, 1, 100, 0, 720
        ) + b"abc"
        with pytest.raises(ProtocolError, match="dimensions"):
            unpack_frame(bad_dim)

    def test_rejects_oversized_or_empty_payload(self) -> None:
        with pytest.raises(ProtocolError, match="empty"):
            pack_frame(
                codec_id=CODEC_JPEG,
                seq=1,
                capture_ts_ms=0,
                width=10,
                height=10,
                payload=b"",
            )
        with pytest.raises(ProtocolError, match="maximum"):
            pack_frame(
                codec_id=CODEC_JPEG,
                seq=1,
                capture_ts_ms=0,
                width=10,
                height=10,
                payload=b"x" * (MAX_PAYLOAD_BYTES + 1),
            )


class TestLanIpValidation:
    @pytest.mark.parametrize(
        "ip",
        [
            "10.0.0.1",
            "10.255.255.254",
            "172.16.0.1",
            "172.31.255.254",
            "192.168.0.1",
            "192.168.1.42",
            "127.0.0.1",
            "::1",
            "::ffff:192.168.1.25",
            "::ffff:127.0.0.1",
        ],
    )
    def test_allows_private_and_loopback(self, ip: str) -> None:
        assert is_allowed_lan_ip(ip) is True

    @pytest.mark.parametrize(
        "ip",
        [
            "",
            "not-an-ip",
            "8.8.8.8",
            "1.1.1.1",
            "172.15.255.255",
            "172.32.0.1",
            "100.64.0.1",
            "169.254.1.1",
            "::ffff:8.8.8.8",
            "2001:db8::1",
        ],
    )
    def test_rejects_public_and_invalid_ips(self, ip: str) -> None:
        assert is_allowed_lan_ip(ip) is False


class TestQrUri:
    def test_build_and_parse_roundtrip(self) -> None:
        uri = build_qr_uri(ip="192.168.1.25", port=8765, token="abc_123-XYZ")
        assert uri.startswith("viperlink://connect?")
        parsed = parse_qr_uri(uri)
        assert parsed.version == 1
        assert parsed.ip == "192.168.1.25"
        assert parsed.port == 8765
        assert parsed.token == "abc_123-XYZ"

    @pytest.mark.parametrize(
        "uri",
        [
            "",
            "https://connect?v=1&ip=192.168.1.2&port=8765&token=abc",
            "viperlink://other?v=1&ip=192.168.1.2&port=8765&token=abc",
            "viperlink://connect?v=2&ip=192.168.1.2&port=8765&token=abc",
            "viperlink://connect?v=1&ip=8.8.8.8&port=8765&token=abc",
            "viperlink://connect?v=1&ip=192.168.1.2&port=80&token=abc",
            "viperlink://connect?v=1&ip=192.168.1.2&port=70000&token=abc",
            "viperlink://connect?v=1&ip=192.168.1.2&port=8765",
            "viperlink://connect?v=1&ip=192.168.1.2&port=8765&token=   ",
        ],
    )
    def test_rejects_invalid_qr_uris(self, uri: str) -> None:
        with pytest.raises(ProtocolError):
            parse_qr_uri(uri)


class TestControlMessages:
    def test_hello_roundtrip(self) -> None:
        msg = build_hello(quality="high", device_name="Pixel 9")
        decoded = decode_json_message(encode_json_message(msg))
        hello = parse_hello(decoded)
        assert hello.version == 1
        assert hello.codecs == ("jpeg",)
        assert hello.quality == "high"
        assert hello.device_name == "Pixel 9"

    def test_welcome_and_error_shape(self) -> None:
        welcome = build_welcome(
            codec_name="jpeg",
            codec_id=CODEC_JPEG,
            profile=QUALITY_PROFILES["medium"],
        )
        assert welcome["type"] == "welcome"
        assert welcome["max_width"] == 1280
        assert welcome["max_height"] == 720
        assert welcome["target_fps"] == 20

        err = build_error("SESSION_BUSY", "Ocupado")
        assert err == {"type": "error", "code": "SESSION_BUSY", "message": "Ocupado"}

    def test_set_quality_and_ping_pong(self) -> None:
        sq = decode_json_message(encode_json_message(build_set_quality("low")))
        assert parse_set_quality(sq) == "low"
        with pytest.raises(ProtocolError):
            parse_set_quality({"type": "set_quality", "quality": "ultra"})

        ping = decode_json_message(encode_json_message(build_ping(98765)))
        assert parse_ping(ping) == 98765
        pong = build_pong(98765, 111)
        assert pong == {"type": "pong", "client_ts_ms": 98765, "server_ts_ms": 111}

        with pytest.raises(ProtocolError):
            decode_json_message("{not-json")
        with pytest.raises(ProtocolError):
            decode_json_message('["not-an-object"]')
        with pytest.raises(ProtocolError):
            decode_json_message('{"foo": 1}')
