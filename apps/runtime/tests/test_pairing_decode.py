"""Decode synthetic pairing QRs locally with macOS CoreImage."""

import asyncio
import importlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from urllib.parse import quote

from agw.service import Service


SWIFT = r"""
import Foundation
import CoreImage
import CoreGraphics
let data = FileHandle.standardInput.readDataToEndOfFile()
let obj = try! JSONSerialization.jsonObject(with: data) as! [String: Any]
let matrix = obj["matrix"] as! [[Bool]]
let expected = obj["expected"] as! String
let n = matrix.count, scale = 8, width = n * scale
var pixels = [UInt8](repeating: 255, count: width * width)
for y in 0..<n {
    for x in 0..<n where matrix[y][x] {
        for dy in 0..<scale {
            for dx in 0..<scale {
                pixels[(y * scale + dy) * width + x * scale + dx] = 0
            }
        }
    }
}
let image = CIImage(bitmapData: Data(pixels), bytesPerRow: width,
    size: CGSize(width: width, height: width), format: .L8,
    colorSpace: CGColorSpaceCreateDeviceGray())
let detector = CIDetector(ofType: CIDetectorTypeQRCode, context: nil,
    options: [CIDetectorAccuracy: CIDetectorAccuracyHigh])!
let codes = detector.features(in: image).compactMap { ($0 as? CIQRCodeFeature)?.messageString }
print(codes.count == 1 && codes[0] == expected)
"""


@unittest.skipUnless(
    sys.platform == "darwin" and shutil.which("swiftc"),
    "Requires macOS Swift/CoreImage",
)
class PairingDecodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="agw-qr-decode-")
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name)
        cls.env = {
            "HOME": str(cls.root),
            "TMPDIR": str(cls.root) + "/",
            "PATH": "/usr/bin:/bin:/opt/homebrew/bin",
        }
        source = cls.root / "decode.swift"
        source.write_text(SWIFT)
        cls.decoder = cls.root / "decode"
        try:
            result = subprocess.run(
                [
                    "swiftc",
                    "-module-cache-path",
                    str(cls.root / "cache"),
                    str(source),
                    "-o",
                    str(cls.decoder),
                ],
                env=cls.env,
                capture_output=True,
                timeout=90,
            )
        except (OSError, subprocess.TimeoutExpired):
            raise unittest.SkipTest(
                "Local Swift/CoreImage compiler unavailable"
            ) from None
        if result.returncode:
            raise unittest.SkipTest("Local Swift/CoreImage compiler unavailable")

    def decoded_matches(self, matrix, expected):
        result = subprocess.run(
            [str(self.decoder)],
            input=json.dumps({"matrix": matrix, "expected": expected}),
            env=self.env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        return result.returncode == 0 and result.stdout.strip() == "true"

    @staticmethod
    def url(value):
        prefix = "https://chatgpt.com/codex/pair?pairing_code="
        return prefix + quote(value, safe="")

    def test_service_and_terminal_encode_full_values(self):
        values = ["synthetic +/=&?%# space", "different +/=&?%# space"]
        matrices = []
        module = importlib.import_module("agw.__main__")
        import qrcode

        async def exercise(value):
            pair = {
                "pairingCode": value,
                "manualPairingCode": "synthetic",
                "expiresAt": 4070908800,
            }
            service = Service(SimpleNamespace(profiles={"mock": None}))
            service.hosts["mock"] = object()
            service.transport.call = AsyncMock(return_value=pair)
            view = await service.control({"op": "pairView", "host": "mock"})
            self.assertTrue(set(view) == {"qr", "expiresAt"})
            captured = []

            def capture(qr, *args, **kwargs):
                captured.append(qr.get_matrix())

            with (
                patch.object(module, "command", AsyncMock(return_value=pair)),
                patch.object(sys.stdout, "isatty", return_value=True),
                patch("builtins.print"),
                patch.object(
                    qrcode.QRCode, "print_ascii", autospec=True, side_effect=capture
                ),
            ):
                await module.cli(SimpleNamespace(command="pair", agent="mock"))
            self.assertTrue(len(captured) == 1)
            return view["qr"], captured[0]

        with patch("agw.service.HOME", self.root):
            for value in values:
                web, terminal = asyncio.run(exercise(value))
                expected = self.url(value)
                self.assertTrue(self.decoded_matches(web, expected))
                self.assertTrue(self.decoded_matches(terminal, expected))
                matrices.append(web)
            self.assertTrue(matrices[0] != matrices[1])

            existing = self.url(values[0])
            web, terminal = asyncio.run(exercise(existing))
            self.assertTrue(self.decoded_matches(web, existing))
            self.assertTrue(self.decoded_matches(terminal, existing))


if __name__ == "__main__":
    unittest.main()
