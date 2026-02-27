def classFactory(iface):
    from .plugin import QgisAutoPlugin
    return QgisAutoPlugin(iface)
