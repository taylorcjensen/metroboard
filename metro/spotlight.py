"""Select exact services before trains sharing a line color are merged."""

# Keep the red channel visible even at the panel's minimum steady brightness.
DIM_WARM = (104, 64, 32)


def selected(settings):
    route = settings.get('spotlight', 'Off')
    return None if route == 'Off' else route


def codes(routes, normal, focus, dim):
    # Remap once per projection, not once per vehicle in the Viper loop.
    return bytes(normal[i] if route == focus else dim for i, route in enumerate(routes))
