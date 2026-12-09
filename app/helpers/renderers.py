import orjson

from rest_framework.renderers import JSONRenderer
from rest_framework.utils.encoders import JSONEncoder

_ORJSON_OPTIONS = (
    # Let DRF's encoder format date/time values, so the output stays byte-for-byte the same
    # as with the stdlib renderer (e.g. "Z" suffix for UTC instead of "+00:00").
    orjson.OPT_PASSTHROUGH_DATETIME |
    # The stdlib encoder accepts non-string keys (ints, ...) and stringifies them.
    orjson.OPT_NON_STR_KEYS
)

_drf_default = JSONEncoder().default


class OrjsonRenderer(JSONRenderer):
    '''Drop-in replacement for DRF's JSONRenderer using orjson.

    orjson encodes several times faster than the stdlib json module. Types orjson does not know
    (lazy translation strings, Decimal, datetime, timedelta, ...) fall back to DRF's own encoder.
    Indented output (browsable/pretty requests) still goes through the stdlib path.
    '''

    def render(self, data, accepted_media_type=None, renderer_context=None):
        if data is None:
            return b''
        renderer_context = renderer_context or {}
        if self.get_indent(accepted_media_type, renderer_context):
            return super().render(data, accepted_media_type, renderer_context)

        ret = orjson.dumps(data, default=_drf_default, option=_ORJSON_OPTIONS)
        # Same escaping as DRF's JSONRenderer: U+2028/U+2029 are valid JSON but not valid
        # JavaScript, so they are escaped to keep the output safe to embed.
        if b'\xe2\x80\xa8' in ret or b'\xe2\x80\xa9' in ret:
            ret = ret.replace(b'\xe2\x80\xa8', b'\\u2028').replace(b'\xe2\x80\xa9', b'\\u2029')
        return ret


class GeoJSONRenderer(OrjsonRenderer):
    """ Renders geojson.

    It is used if a client sends an "Accept: application/geo+json" header or uses the
    "format=geojson" query parameter.

    """
    media_type = 'application/geo+json'
    format = 'geojson'
