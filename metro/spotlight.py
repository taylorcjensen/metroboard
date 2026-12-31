"""Select exact services before trains sharing a line color are merged."""

# NYC Low warm white in the same logical RGB space as the line colors.
DIM_WARM = (50, 23, 4)


def selected(settings):
    route = settings.get('spotlight', 'Off')
    return None if route == 'Off' else route


def codes(routes, normal, focus, dim):
    # Remap once per projection, not once per vehicle in the Viper loop.
    return bytes(normal[i] if route == focus else dim for i, route in enumerate(routes))
