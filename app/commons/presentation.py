from groups.models import Group


def group_strip(target):
    if not isinstance(target, Group):
        return None
    emblem = target.emblem
    return {
        'name': target.title, 'slug': target.slug,
        'fg': emblem.fg if emblem and emblem.fg else '#333333',
        'bg': emblem.bg if emblem and emblem.bg else '#eeeeee',
        'palette': emblem.palette if emblem else [],
        'initials': emblem.initials if emblem else '',
    }
