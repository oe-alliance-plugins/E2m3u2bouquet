"""Parts of the embedded skins, for all screens that the skin of the receiver does not contain. They are made for
1280x720, "resolution" adapts them to the current resolution each time a screen is opened.
"""
from Tools.Directories import SCOPE_CURRENT_SKIN, resolveFilename
from Tools.LoadPixmap import LoadPixmap

BUTTONS = (('key_red', '#9f1313'), ('key_green', '#1f771f'), ('key_yellow', '#a08500'), ('key_blue', '#18188b'))
ICON = 'MultiContentEntryPixmapAlphaBlend(pos=(10, 1), size=(32, 32), png=0, flags=BT_SCALE)'


def get_skin(buttons, widgets, width=800, height=560):
	"""Screen with the first color buttons at the top"""
	keys = ''.join('<widget name="{}" position="{},10" size="180,40" backgroundColor="{}" foregroundColor="#ffffff" font="Regular;20" halign="center" valign="center" />'
					.format(name, 10 + 190 * num, color) for num, (name, color) in enumerate(BUTTONS[:buttons]))
	return '<screen position="center,center" size="{},{}" resolution="1280,720">{}{}</screen>'.format(width, height, keys, widgets)


def get_text(left, width, index):
	"""Column of a list"""
	return 'MultiContentEntryText(pos=({}, 0), size=({}, 34), font=0, flags=RT_HALIGN_LEFT | RT_VALIGN_CENTER, text={})'.format(left, width, index)


def get_list(height, *columns):
	return ('<widget source="list" render="Listbox" position="10,60" size="780,{}" scrollbarMode="showOnDemand"><convert type="TemplatedMultiContent">'
			'{{"template": [{}], "fonts": [gFont("Regular", 22)], "itemHeight": 34}}</convert></widget>').format(height, ', '.join(columns))


def load_icon(name):
	"""Load an icon of the skin, None if there is none"""
	for path in ('icons/{}.png', 'skin_default/icons/{}.png'):
		icon = LoadPixmap(cached=True, path=resolveFilename(SCOPE_CURRENT_SKIN, path.format(name)))
		if icon:
			return icon
	return None
