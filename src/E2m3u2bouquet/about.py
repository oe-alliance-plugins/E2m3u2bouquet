from Components.ActionMap import ActionMap
from Components.Button import Button
from Components.Label import Label
from Screens.Screen import Screen

from . import _, __version__
from .skinparts import get_skin


class E2m3u2b_About(Screen):
	skin = get_skin(1, '<widget name="about" position="10,60" size="780,490" font="Regular;20" />')

	def __init__(self, session):
		Screen.__init__(self, session)
		self.setTitle(_('About'))
		self.skinName = ['E2m3u2b_About', 'AutoBouquetsMaker_About']

		self['about'] = Label('\n'.join((
			'IPTV Bouquet Maker {}'.format(__version__),
			_('Creates bouquets from the playlists of IPTV providers'),
			_('This plugin is free and should not be resold'),
			'https://www.suls.co.uk',
			'https://github.com/su1s/e2m3u2bouquet',
			'',
			_('Developers:'),
			'- Doug Mackay',
			'- Dave Sully (suls)',
			'',
			_('With the help of:'),
			"- Tommy Burke's (@tommycahir) enigma2 guides",
			'- EPG Importer',
			'- AutoBouquetsMaker',
		)))
		self['key_red'] = Button(_('Close'))
		self['actions'] = ActionMap(['SetupActions', 'ColorActions', 'MenuActions'], {'red': self.close, 'cancel': self.close, 'menu': self.close}, -2)
