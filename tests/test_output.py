import pytest
from datetime import datetime, timezone
from pathlib import Path
from deep_framex.output.output_frames import validate_filename_template, _render_filename
from deep_framex.models.core import ExtractedFrame, FrameMetadata
import numpy as np


# Fixture: minimal ExtractedFrame for _render_filename tests.
@pytest.fixture
def frame():
    meta = FrameMetadata(
        utc_timestamp=datetime(2025, 10, 15, 10, 25, 18, tzinfo=timezone.utc),
        video_path=Path("/data/video.mov"),
        offset_s=30.0,
        sensor_snapshot={"depth": 371.2, "latitude": -32.5},
        project_metadata={"dive_id": "S9999", "cruise_id": "FKTEST999"},
    )
    return ExtractedFrame(frame=np.zeros((100, 100, 3), dtype=np.uint8), metadata=meta)


# validate_filename_template, all builtin keys.
def test_validate_filename_template():
    validate_filename_template("{utc}_{video_stem}.jpg", [], [])

# validate_filename_template, sensor and metadata keys accepted.
def test_valid_filename_template_sensor_and_metadata_keys():
    validate_filename_template("{utc}_{cruise_id}_{dive_id}_{depth}m_{video_stem}.jpg",
                               ["depth"], ["cruise_id", "dive_id"])

# validate_filename_template, unknown key raises with did-you-mean hint.
def test_validate_filename_template_unknown_key():
    with pytest.raises(ValueError):
        validate_filename_template("{utc}_{cruise_id}_{dive_id}_{dopth}m_{video_stem}.jpg",
                               ["depth"], ["cruise_id", "dive_id"])

# validate_filename_template, invalid format syntax raises.
def test_validate_filename_invalid_syntax():
     with pytest.raises(ValueError):
        validate_filename_template("{utc_{cruise_id}_{dive_id}_{depth}m_{video_stem}.jpg",
                               ["depth"], ["cruise_id", "dive_id"])

# _render_filename, None template uses default pattern.
def test_render_filename_default(frame):
    assert _render_filename(frame, None) == "20251015T102518000000_video.jpg"

# _render_filename, template renders correctly with known keys.
def test_render_filename_basic(frame):
    assert (_render_filename(frame, "{utc}_{cruise_id}_{dive_id}_{depth}m_{video_stem}.jpg")
                            == "20251015T102518000000_FKTEST999_S9999_371.2m_video.jpg")

# _render_filename, bad key in template falls back to default silently.
def test_render_filename_fallback(frame):
    assert (_render_filename(frame, "{utc}_{banana}_{dive_id}_{depth}m_{video_stem}.jpg")
                            == "20251015T102518000000_video.jpg")

# validate_filename_template, padded index format specs accepted.
def test_validate_filename_template_index():
    validate_filename_template("{video_stem}_{index:05d}_{index1:05d}.jpg", [], [])

# _render_filename, index is zero-based and index1 one-based.
def test_render_filename_index(frame):
    assert _render_filename(frame, "{video_stem}_{index:05d}_{index1:05d}.jpg", 7) == "video_00007_00008.jpg"

# validate_filename_template, the derived distance_along key is an ordinary
# sensor key once imported, so it is available to templates.
def test_validate_filename_template_distance_along():
    validate_filename_template("{utc}_{distance_along:06.0f}.jpg", ["distance_along"], [])

# _render_filename, distance_along renders at whatever precision the template asks
# for — the raw interpolated float is the user's to format.
def test_render_filename_distance_along():
    meta = FrameMetadata(
        utc_timestamp=datetime(2025, 10, 15, 10, 25, 18, tzinfo=timezone.utc),
        video_path=Path("/data/dive01.mov"),
        offset_s=30.0,
        sensor_snapshot={"distance_along": 842.456},
    )
    frame = ExtractedFrame(frame=np.zeros((8, 8, 3), dtype=np.uint8), metadata=meta)
    assert _render_filename(frame, "{video_stem}_{distance_along:06.0f}m.jpg") == \
        "dive01_000842m.jpg"
    assert _render_filename(frame, "{video_stem}_{distance_along:.1f}m.jpg") == \
        "dive01_842.5m.jpg"

# _render_filename, missing extension gets .jpg appended.
def test_render_filename_no_extension(frame):
    assert _render_filename(frame, "{utc}_{depth}") == "20251015T102518000000_371.2.jpg"

# _render_filename, unsupported extension gets .jpg appended (a run never gets
# here: validate_filename_template rejects these templates first).
def test_render_filename_unsupported_extension(frame):
    assert _render_filename(frame, "{utc}.png") == "20251015T102518000000.png.jpg"

# _render_filename, supported extensions are kept, case-insensitively.
@pytest.mark.parametrize("ext", [".jpg", ".jpeg", ".tif", ".tiff", ".JPG", ".TIFF"])
def test_render_filename_supported_extension_kept(frame, ext):
    assert _render_filename(frame, "{utc}" + ext) == "20251015T102518000000" + ext

# validate_filename_template rejects image extensions write_frame cannot save,
# rather than letting the run write JPEGs named "....png.jpg".
@pytest.mark.parametrize("template", ["{utc}.png", "{utc}_{video_stem}.GIF", "{utc}.bmp", "{utc}.webp"])
def test_validate_rejects_unsupported_image_extension(template):
    with pytest.raises(ValueError, match="cannot write"):
        validate_filename_template(template, [], [])

# A template with no extension is still accepted; .jpg is appended when rendering.
def test_validate_accepts_template_without_extension():
    validate_filename_template("{utc}_{depth}", ["depth"], [])
