"""Optional commerce read boundary; Commons never imports a commerce app."""

_offering_reader = None


def register_offering_reader(reader):
    """Called at app startup. Reader returns public price/status and optional checkout identity, or None."""
    if reader is not None and not callable(reader):
        raise TypeError('The offering reader must be callable.')
    global _offering_reader
    _offering_reader = reader


def offering_for_leaf(leaf):
    result = _offering_reader(leaf) if _offering_reader is not None else None
    if result is None:
        return None
    fields = ('price', 'currency', 'availability')
    if not isinstance(result, dict) or any(field not in result for field in fields):
        return None
    if (type(result['price']) is not int or result['price'] < 0
            or not isinstance(result['currency'], str) or len(result['currency']) != 3
            or not isinstance(result['availability'], str)
            or result['availability'] not in {'available', 'on_hold', 'sold', 'unlimited'}):
        return None
    public = {field: result[field] for field in fields}
    # Optional additive checkout fields; never pass arbitrary commerce/provider data.
    slug = result.get('slug')
    options = result.get('fulfilment_options')
    if isinstance(slug, str) and slug and len(slug) <= 255:
        public['slug'] = slug
    if isinstance(options, list) and all(isinstance(value, str) for value in options):
        public['fulfilment_options'] = list(options)
    return public
