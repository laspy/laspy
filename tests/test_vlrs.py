import io
from pathlib import Path

import numpy as np
import pytest

import laspy
from tests import test_common


def test_adding_classification_lookup():
    simple = laspy.read(test_common.simple_las)
    classification_lookup = laspy.vlrs.known.ClassificationLookupVlr()

    assert len(classification_lookup.lookups) == 0
    classification_lookup[20] = "computer"
    assert len(classification_lookup.lookups) == 1
    classification_lookup[17] = "car"

    simple.vlrs.append(classification_lookup)

    simple = test_common.write_then_read_again(simple)
    classification_lookups = simple.vlrs.get("ClassificationLookupVlr")[0]

    assert classification_lookups[20] == "computer"
    assert classification_lookups[17] == "car"


def test_lookup_out_of_range():
    classification_lookup = laspy.vlrs.known.ClassificationLookupVlr()
    with pytest.raises(ValueError):
        classification_lookup[541] = "LiquidWater"

    with pytest.raises(ValueError):
        classification_lookup[-42] = "SolidWater"


def test_adding_extra_bytes_vlr_by_hand():
    """
    Test that if someone adds an ExtraBytesVlr by himself
    without having matching extra bytes in the point record, the
    ExtraByteVlr is removed before writing
    """

    simple = laspy.read(test_common.simple_las)
    ebvlr = laspy.vlrs.known.ExtraBytesVlr()
    ebs = laspy.vlrs.known.ExtraBytesStruct(data_type=3, name="Fake".encode())
    ebvlr.extra_bytes_structs.append(ebs)
    simple.vlrs.append(ebvlr)
    assert len(simple.vlrs.get("ExtraBytesVlr")) == 1

    las = laspy.lib.write_then_read_again(simple)
    assert simple.points.point_size == las.points.point_size
    assert len(las.vlrs.get("ExtraBytesVlr")) == 0


def test_geokey_parsing_does_not_require_optional_params():
    las = laspy.read(str(Path(__file__).parent / "data/simple1_3.las"))
    geo_keys = laspy.vlrs.geotiff.parse_geo_tiff_keys_from_vlrs(las.vlrs)
    assert len(geo_keys) == 6


def test_cannot_write_vlrs_with_more_than_uint16_max_bytes():
    las = laspy.read(test_common.simple_las)
    big_junk_vlr = laspy.VLR(
        user_id="LASPY_ID",
        record_id=0,
        description="A VLR full of junk data",
        record_data=b"1" * (65_535 + 1),
    )
    las.vlrs.append(big_junk_vlr)

    with pytest.raises(ValueError):
        with io.BytesIO() as output:
            las.write(output)


def test_type_of_extra_dims_keeps_no_data():
    eb_vlr = laspy.vlrs.known.ExtraBytesVlr()
    eb_vlr.extra_bytes_structs = [
        laspy.vlrs.known.ExtraBytesStruct(
            name=b"height", data_type=9, no_data=np.array([-9999.0])
        ),
        # Raw bytes: options is the byte count (9), whose bits would
        # otherwise look like the no_data and scale flags.
        laspy.vlrs.known.ExtraBytesStruct(name=b"raw_blob", data_type=(0, 9)),
    ]

    height, raw_blob = eb_vlr.type_of_extra_dims()

    assert height.no_data is not None
    assert height.no_data.tolist() == [-9999.0]
    assert raw_blob.scales is None
    assert raw_blob.offsets is None
    assert raw_blob.no_data is None


@pytest.mark.parametrize(
    "dim_type, values, expected_min, expected_max",
    [
        ("f4", [1.0, -9999.0, 5.0, 3.0], [1.0], [5.0]),
        (
            "3f4",
            [[1.0, 2.0, 3.0], [-9999.0] * 3, [4.0, 5.0, 6.0]],
            [1.0, 2.0, 3.0],
            [4.0, 5.0, 6.0],
        ),
    ],
)
def test_rewrite_extra_dim_with_no_data_in_chunks(dim_type, values, expected_min, expected_max):
    """A chunk where every value is no_data must not break the writing."""
    num_elements = len(expected_min)

    header = laspy.LasHeader(point_format=6, version="1.4")
    header.add_extra_dim(
        laspy.ExtraBytesParams("height", dim_type, no_data=[-9999.0] * num_elements)
    )

    las = laspy.LasData(header)
    las.x = np.arange(len(values), dtype=np.float64)
    las["height"] = np.array(values)

    source = io.BytesIO()
    las.write(source)
    source.seek(0)

    output = io.BytesIO()
    with laspy.open(source) as reader:
        new_header = laspy.LasHeader(
            point_format=reader.header.point_format, version="1.4"
        )
        with laspy.open(output, "w", header=new_header, closefd=False) as writer:
            for chunk in reader.chunk_iterator(1):
                writer.write_points(chunk)

    output.seek(0)
    result = laspy.read(output)

    np.testing.assert_array_equal(result["height"], np.array(values))

    struct = result.header.vlrs.get("ExtraBytesVlr")[0].extra_bytes_structs[0]
    assert struct.no_data.tolist() == [-9999.0] * num_elements
    assert struct.min.tolist() == expected_min
    assert struct.max.tolist() == expected_max
