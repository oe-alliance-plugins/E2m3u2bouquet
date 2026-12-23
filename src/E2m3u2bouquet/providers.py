import os
import time

from Components.ActionMap import ActionMap
from Components.Button import Button
from Components.config import ConfigPassword, ConfigSelection, ConfigSelectionNumber, ConfigText, ConfigYesNo, getConfigListEntry
from Components.ConfigList import ConfigListScreen
from Components.FileList import FileList
from Components.Label import Label
from Components.Sources.List import List
from Screens.ChoiceBox import ChoiceBox
from Screens.MessageBox import MessageBox
from Screens.Screen import Screen
from twisted.internet import threads

from . import _, e2m3u2bouquet, log
from .skinparts import ICON, get_list, get_skin, get_text, load_blank, load_icon


class E2m3u2b_Providers(Screen):
	skin = get_skin(4, get_list(490, ICON, get_text(52, 710, 1)) + '<widget name="no_providers" position="10,110" size="780,440" font="Regular;20" zPosition="4" />')
	closed = True  # enigma2 deletes all attributes of the object when the screen is closed

	def __init__(self, session):
		Screen.__init__(self, session)
		self.setTitle(_('Providers'))
		self.skinName = ['E2m3u2b_Providers', 'AutoBouquetsMaker_HideSections']
		self.closed = False
		self.e2m3u2b_config = e2m3u2bouquet.Config()
		self.e2m3u2b_config.read_config()

		self['list'] = List([])
		self['no_providers'] = Label(_('No providers please add one (use green button) or create config.xml file'))
		self['key_red'] = Button(_('Cancel'))
		self['key_green'] = Button(_('Add'))
		self['key_yellow'] = Button(_('Update'))
		self['key_blue'] = Button(_('Bouquets'))
		self['actions'] = ActionMap(['ColorActions', 'SetupActions', 'MenuActions'],
			{
				'ok': self.openSelected,
				'cancel': self.close,
				'red': self.close,
				'green': self.key_add,
				'yellow': self.key_update,
				'blue': self.key_groups,
				'info': self.key_account,
				'menu': self.key_menu,
			}, -2)
		self.onLayoutFinish.append(self.refresh)

	def refresh(self, *args):
		providers = [(load_icon('lock_on' if x.enabled else 'lock_off'), x.name, '') for x in self.e2m3u2b_config.providers.values()]
		self['list'].setList(providers or [(load_blank(), _('No providers'), '')])  # not all skins contain no_providers
		if providers:
			self['no_providers'].hide()
		else:
			self['no_providers'].show()

	def get_selected(self):
		current = self['list'].getCurrent()
		return self.e2m3u2b_config.providers.get(current[1]) if current else None

	def key_add(self):
		provider = e2m3u2bouquet.ProviderConfig()
		provider.num = len(self.e2m3u2b_config.providers)
		provider.enabled = True
		self.session.openWithCallback(self.refresh, E2m3u2b_Providers_Config, self.e2m3u2b_config, provider)

	def openSelected(self):
		provider = self.get_selected()
		if provider:
			self.session.openWithCallback(self.refresh, E2m3u2b_Providers_Config, self.e2m3u2b_config, provider)

	def key_menu(self):
		provider = self.get_selected()
		choices = []
		if provider:
			choices = [
				(_('Update only this provider'), self.key_update),
				(_('Select and sort bouquets'), self.key_groups),
				(_('Account information'), self.key_account),
				(_('Assign the EPG of the channels'), self.key_channels),
				(_('Update even if most channels are missing'), self.key_force_update),
			]
		choices.append((_('Enter a provider with the browser'), self.key_web))
		self.session.openWithCallback(self.menu_callback, ChoiceBox, title=provider.name if provider else _('Providers'), list=choices)

	def menu_callback(self, choice=None):
		if choice:
			choice[1]()

	def key_force_update(self):
		self.key_update(True)

	def key_update(self, accept_short_playlist=False):
		provider = self.get_selected()
		if provider and provider.enabled:
			from .menu import E2m3u2b_Update
			self.session.openWithCallback(self.reload, E2m3u2b_Update, None, provider.name, accept_short_playlist)
		elif provider:
			self.session.open(MessageBox, _('This provider is disabled.'), MessageBox.TYPE_INFO, timeout=5)

	def reload(self, *args):
		"""The update can have changed the name and addresses of the provider"""
		self.e2m3u2b_config.read_config()
		self.refresh()

	def key_groups(self):
		provider = self.get_selected()
		if provider:
			self.session.openWithCallback(self.groups_callback, E2m3u2b_Groups, provider)

	def groups_callback(self, changed=False):
		if changed:
			self.session.open(MessageBox, _('The selection is used at the next update of the bouquets.'), MessageBox.TYPE_INFO, timeout=5)

	def key_channels(self):
		from .channels import E2m3u2b_Channels
		self.session.openWithCallback(self.groups_callback, E2m3u2b_Channels, self.get_selected())

	def key_web(self):
		try:
			from .webinput import E2m3u2b_WebInput
		except ImportError as e:
			print('[e2m3u2b] no web server: ', e, file=log)
			self.session.open(MessageBox, _('The package python3-twisted-web is missing.'), MessageBox.TYPE_ERROR, timeout=10)
			return
		self.session.openWithCallback(self.refresh, E2m3u2b_WebInput, self.e2m3u2b_config)

	def key_account(self):
		provider = self.get_selected()
		if provider:
			d = threads.deferToThread(e2m3u2bouquet.Provider(provider).get_account_info)
			d.addCallbacks(lambda info: self.show_account(provider.name, info), lambda failure: self.show_account(provider.name, None))

	def show_account(self, name, info):
		if self.closed:
			return
		if not info:
			text = _('No account information. It is only available for playlists of Xtream Codes servers.')
		else:
			expires = e2m3u2bouquet.to_int(info.get('exp_date'))
			text = '{}\n\n{} {}\n{} {}\n{} {} / {}'.format(
				name,
				_('Status:'), info.get('status') or '-',
				_('Expires:'), time.strftime('%d.%m.%Y', time.localtime(expires)) if expires else _('never'),
				_('Connections:'), info.get('active_cons') or 0, info.get('max_connections') or '-')
		self.session.open(MessageBox, text, MessageBox.TYPE_INFO)


class E2m3u2b_Providers_Config(ConfigListScreen, Screen):
	skin = get_skin(4, '<widget name="config" position="10,60" size="880,385" font="Regular;22" itemHeight="35" scrollbarMode="showOnDemand" />'
		'<widget name="description" position="10,455" size="880,135" font="Regular;20" />'
		'<widget name="HelpWindow" position="400,550" size="1,1" />', 900, 600)

	def __init__(self, session, providers_config, provider):
		Screen.__init__(self, session)
		self.e2m3u2b_config = providers_config
		self.provider = provider
		self.is_new = not provider.name
		self.setTitle(_('Provider Configure - {}').format(provider.name or _('New provider')))
		self.skinName = ['E2m3u2b_Providers_Config', 'AutoBouquetsMaker_ProvidersSetup']

		def text():
			return ConfigText(default='', fixed_size=False, visible_width=20)

		def selection(*choices):
			return ConfigSelection(default=choices[0][0], choices=list(choices))

		stream_types = ('1', '4097', '5001', '5002')
		self.provider_delete = ConfigYesNo(default=False)
		self.options = {  # the names are the ones of ProviderConfig
			'name': text(),
			'enabled': ConfigYesNo(default=False),
			'settings_level': selection(('simple', _('simple')), ('expert', _('expert'))),
			'm3u_url': text(),
			'epg_url': text(),
			'username': text(),
			'password': ConfigPassword(default='', fixed_size=False),
			'multi_vod': ConfigYesNo(default=False),
			'picons': ConfigYesNo(default=False),
			'bouquet_top': selection((False, _('bottom')), (True, _('top'))),
			'all_bouquet': ConfigYesNo(default=False),
			'iptv_types': ConfigYesNo(default=False),
			'streamtype_tv': selection(*((x, x or _('Default')) for x in ('', *stream_types))),
			'streamtype_vod': selection(*((x, x or _('Default')) for x in ('', *stream_types[1:]))),
			'sref_override': ConfigYesNo(default=False),
			'bouquet_download': ConfigYesNo(default=False),
			'epg_offset': ConfigSelectionNumber(-12, 12, 1, default=0),
			'xtream_api': ConfigYesNo(default=False),
			'bouquet_folder': ConfigYesNo(default=False),
			'new_bouquet': ConfigYesNo(default=False),
			'remove_duplicates': ConfigYesNo(default=False),
			'quality_filter': selection(('', _('off')), ('no_sd', _('no SD if available in HD')), ('no_uhd', _('no UHD'))),
			'exclude_regex': text(),
			'dvb_epg': ConfigYesNo(default=False),
			'epg_match': ConfigYesNo(default=False),
			'epg_countries': text(),
			'clean_names': selection(('', _('off')), ('country', _('country')), ('quality', _('quality')), ('all', _('country and quality'))),
			'name_rules': text(),
		}
		for name, option in self.options.items():
			value = getattr(provider, name)
			if name in ('streamtype_tv', 'streamtype_vod') and value and value not in stream_types:  # another player, entered in config.xml
				option.setChoices([(x, x or _('Default')) for x in ('', value, *stream_types)], default='')
			option.value = value

		self['description'] = Label()
		self['pleasewait'] = Label()  # for skins that contain it
		self['key_red'] = Button(_('Cancel'))
		self['key_green'] = Button(_('Save'))
		self['key_yellow'] = Button(_('Delete'))
		self['key_blue'] = Button(_('File'))
		self.onChangedEntry = []
		self.list = []
		ConfigListScreen.__init__(self, self.list, session=session, on_change=self.changedEntry)
		self['actions'] = ActionMap(['SetupActions', 'ColorActions', 'VirtualKeyboardActions', 'MenuActions'],
			{
				'ok': self.keySave,
				'cancel': self.keyCancel,
				'red': self.keyCancel,
				'green': self.keySave,
				'yellow': self.key_delete,
				'blue': self.key_file,
				'menu': self.keyCancel,
			}, -2)
		self['config'].onSelectionChanged.append(self.selectionChanged)
		self.onLayoutFinish.append(self.layout_finished)

	def layout_finished(self):
		self['pleasewait'].hide()
		self.create_setup()

	def getCurrentDescription(self):
		current = self['config'].getCurrent()
		return current[2] if current and len(current) > 2 else ''

	def selectionChanged(self):
		self['description'].setText(self.getCurrentDescription())

	def create_setup(self):
		self.list = []

		def add(name, title, description):
			self.list.append(getConfigListEntry(title, self.options[name], description))

		add('name', _('Name:'), _('Provider name'))
		if not self.is_new:
			self.list.append(getConfigListEntry(_('Delete:'), self.provider_delete, _('Delete provider {}').format(self.provider.name)))
		if not self.provider_delete.value:
			add('enabled', _('Enabled:'), _('Enable provider {}').format(self.provider.name))
			if self.options['enabled'].value:
				self.add_options(add)
		self['config'].setList(self.list)

	def add_options(self, add):
		add('settings_level', _('Setup mode:'), _('Choose level of settings. Expert shows all options'))
		if not self.provider.provider_hide_urls:
			add('m3u_url', _('M3U url:'), _('Address of the playlist or the path of a file on the receiver, also packed (gz, xz, zip). Press the blue key to select a file. USERNAME & PASSWORD will be replaced by values below'))
			add('epg_url', _('EPG url:'), _('Address of the EPG, leave it empty to use the one of the playlist. USERNAME & PASSWORD will be replaced by values below'))
		add('username', _('Username:'), _('If set will replace USERNAME placeholder in urls'))
		add('password', _('Password:'), _('If set will replace PASSWORD placeholder in urls'))
		add('multi_vod', _('Multi VOD:'), _('Enable to create multiple VOD bouquets rather than single VOD bouquet'))
		add('picons', _('Picons:'), _('Automatically download Picons'))
		add('bouquet_top', _('IPTV bouquet position'), _('Select where to place IPTV bouquets'))
		add('all_bouquet', _('Create all channels bouquet:'), _('Create a bouquet containing all channels'))
		add('xtream_api', _('Use Xtream API:'), _('Faster with large playlists of Xtream Codes servers (address with get.php). Live channels and movies only, series need the playlist. If it fails the playlist is used'))
		add('bouquet_folder', _('Bouquets in one folder:'), _('Put all bouquets of this provider into one bouquet'))
		add('new_bouquet', _('Bouquet with new channels:'), _('Create a bouquet with the channels the provider has added in the last 7 days'))
		add('dvb_epg', _('EPG and picon of satellite channels:'), _('Channels with the same name as a satellite, cable or terrestrial channel in your bouquets use its EPG and picon. Such channels are not part of the EPG import'))
		add('epg_match', _('Find the EPG by name:'), _('Find the EPG of channels whose id is missing or wrong by their name. The start of the EPG file is downloaded for this'))
		if self.options['dvb_epg'].value or self.options['epg_match'].value:
			add('epg_countries', _('Countries for the EPG:'), _('Countries of your satellite channels, e.g. DE, AT. Leave it empty to use the ones of the language of the receiver'))
		add('clean_names', _('Remove from the names:'), _('Shorten the names of the channels: "DE: RTL HD" becomes "RTL HD", "DE: RTL" or "RTL". The quality stays if a bouquet has a channel in several qualities'))
		if self.options['settings_level'].value == 'expert':
			add('iptv_types', _('All IPTV type:'), _('Normally should be left disabled. Setting to enabled may allow recording on some boxes. If you playback issues (e.g. stuttering on channels) set back to disabled'))
			add('streamtype_tv', _('TV Stream Type:'), _('Stream type for TV services'))
			add('streamtype_vod', _('VOD Stream Type:'), _('Stream type for VOD services'))
			add('sref_override', _('Override service refs'), _('Should be left disabled unless you need to use the override.xml to override service refs (e.g. for DVB to IPTV EPG mapping)'))
			add('bouquet_download', _('Check providers bouquet'), _('Enable this option to check and use providers custom service refs'))
			add('epg_offset', _('EPG time offset:'), _('Hours to add to the times of the EPG if all programmes are shown too early or too late'))
			add('remove_duplicates', _('Remove duplicate channels:'), _('Keep only the first of several channels with the same name in a bouquet'))
			add('quality_filter', _('Quality filter:'), _('Remove SD channels if the same bouquet contains them in HD or UHD, or remove all UHD channels'))
			add('exclude_regex', _('Remove channels (regex):'), _('Live channels are removed if their name matches this regular expression, e.g. ^###|PPV'))
			add('name_rules', _('Replace in names (regex):'), _('Regular expression=>new text, several separated by ;; e.g. ^VIP =>;;Fernsehen=>TV'))

	def changedEntry(self):
		for function in self.onChangedEntry:  # display of the receiver
			function()
		current = self['config'].getCurrent()
		# these options show or hide other options
		if current and current[1] in (self.provider_delete, self.options['enabled'], self.options['settings_level'], self.options['dvb_epg'], self.options['epg_match']):
			self.create_setup()

	def show_error(self, text):
		self.session.open(MessageBox, text, MessageBox.TYPE_ERROR, timeout=10)

	def is_updating(self):
		"""The files of a provider must not be changed while an update writes them"""
		if e2m3u2bouquet.Status.is_running:
			self.show_error(_('Update still in progress. Please wait.'))
		return e2m3u2bouquet.Status.is_running

	def keySave(self):
		if self.is_updating():
			return
		if self.provider_delete.value:
			self.key_delete()
			return
		name = self.options['name'].value.strip()
		if not name:
			self.show_error(_('Please enter a name.'))
			return
		if self.e2m3u2b_config.is_name_used(name, self.provider):
			self.show_error(_('There is already a provider with this name.'))
			return

		old_file_name = self.provider.get_file_name()
		for key, option in self.options.items():
			setattr(self.provider, key, option.value.strip() if key in ('name', 'm3u_url', 'epg_url', 'epg_countries') else option.value)
		if not self.provider.m3u_url:
			self.provider.enabled = False
		if not self.is_new and self.provider.get_file_name() != old_file_name:
			self.change_files(e2m3u2bouquet.rename_provider_files, old_file_name, self.provider.get_file_name())
		self.e2m3u2b_config.save_provider(self.provider)
		print('[e2m3u2b] provider {} saved'.format(name), file=log)
		self.close()

	def keyCancel(self):
		if any(option.value != getattr(self.provider, key) for key, option in self.options.items() if key != 'settings_level'):
			self.session.openWithCallback(self.cancel_confirmed, MessageBox, _('Really close without saving settings?'))
		else:
			self.close()

	def cancel_confirmed(self, result):
		if result:
			self.close()

	def key_file(self):
		if not self.provider.provider_hide_urls:
			path = e2m3u2bouquet.get_local_path(self.options['m3u_url'].value)
			self.session.openWithCallback(self.file_callback, E2m3u2b_File, os.path.dirname(path) if path else '/media/')

	def file_callback(self, path=None):
		if path:
			self.options['m3u_url'].value = path
			self.create_setup()

	def key_delete(self):
		if self.is_new:
			self.close()
		else:
			self.session.openWithCallback(self.delete_confirm, MessageBox, _('Confirm deletion of provider {}').format(self.provider.name), default=False)

	def change_files(self, function, *args):
		try:
			function(*args)
			e2m3u2bouquet.reload_bouquets()
		except OSError as e:
			print('[e2m3u2b] unable to change the files of the provider: ', e, file=log)

	def delete_confirm(self, result):
		if not result or self.is_updating():
			return
		self.change_files(e2m3u2bouquet.remove_provider_files, self.provider.get_file_name())
		self.e2m3u2b_config.providers.pop(self.provider.name, None)
		self.e2m3u2b_config.write_config()
		print('[e2m3u2b] provider {} deleted'.format(self.provider.name), file=log)
		self.close()


class E2m3u2b_Groups(Screen):
	skin = get_skin(4, get_list(440, ICON, get_text(52, 710, 1)) + '<widget name="status" position="10,510" size="780,40" font="Regular;20" halign="center" valign="center" />')
	closed = True  # enigma2 deletes all attributes of the object when the screen is closed

	def __init__(self, session, provider_config):
		Screen.__init__(self, session)
		self.setTitle(_('Select bouquets - {}').format(provider_config.name))
		self.provider = e2m3u2bouquet.Provider(provider_config)
		self.groups = []
		self.moving = False
		self.changed = False
		self.closed = False
		self.icons = (load_icon('lock_off'), load_icon('lock_on'))

		self['list'] = List([])
		self['status'] = Label(_('Please wait...'))
		self['key_red'] = Button(_('Cancel'))
		self['key_green'] = Button(_('Save'))
		self['key_yellow'] = Button(_('All on/off'))
		self['key_blue'] = Button(_('Move'))
		self['actions'] = ActionMap(['OkCancelActions', 'ColorActions'], {'cancel': self.key_cancel, 'red': self.key_cancel}, -2)
		self['edit_actions'] = ActionMap(['OkCancelActions', 'ColorActions'],
			{
				'ok': self.key_ok,
				'green': self.key_save,
				'yellow': self.key_all,
				'blue': self.key_move,
			}, -2)
		self['edit_actions'].setEnabled(False)
		self['move_actions'] = ActionMap(['DirectionActions'],
			{
				'up': lambda: self.move(-1),
				'upRepeated': lambda: self.move(-1),
				'down': lambda: self.move(1),
				'downRepeated': lambda: self.move(1),
				'left': lambda: self.move(-10),
				'leftRepeated': lambda: self.move(-10),
				'right': lambda: self.move(10),
				'rightRepeated': lambda: self.move(10),
			}, -3)
		self['move_actions'].setEnabled(False)
		self.onFirstExecBegin.append(self.load)

	def load(self):
		d = threads.deferToThread(self.provider.load_groups)
		d.addCallbacks(self.loaded, self.load_failed)

	def load_failed(self, failure):
		print('[e2m3u2b] bouquet selection error: ', failure.type.__name__, file=log)
		self.loaded([])

	def loaded(self, groups):
		if self.closed:
			return
		self.groups = groups
		if groups:
			self['edit_actions'].setEnabled(True)
			self.refresh()
		else:
			self['status'].setText(_('No bouquets found. Check the address of the playlist.'))

	def refresh(self, index=0):
		self['list'].setList([(self.icons[group['enabled']], ('>> ' if self.moving and num == index else '') + group['title']) for num, group in enumerate(self.groups)])
		self['list'].setIndex(index)
		if self.moving:
			self['status'].setText(_('Move the bouquet with up/down and left/right, OK to finish'))
		else:
			self['status'].setText(_('{} of {} bouquets enabled').format(sum(group['enabled'] for group in self.groups), len(self.groups)))

	def key_ok(self):
		if self.moving:
			self.key_move()
			return
		index = self['list'].getIndex()
		self.groups[index]['enabled'] = not self.groups[index]['enabled']
		self.changed = True
		self.refresh(index)

	def key_all(self):
		enabled = not all(group['enabled'] for group in self.groups)
		for group in self.groups:
			group['enabled'] = enabled
		self.changed = True
		self.refresh(self['list'].getIndex())

	def key_move(self):
		self.moving = not self.moving
		self['move_actions'].setEnabled(self.moving)
		self.refresh(self['list'].getIndex())

	def move(self, step):
		index = self['list'].getIndex()
		new_index = max(0, min(len(self.groups) - 1, index + step))
		# the VOD bouquets always stay together
		first, last = min(index, new_index), max(index, new_index)
		if first != last and len({group['vod'] for group in self.groups[first:last + 1]}) == 1:
			self.groups.insert(new_index, self.groups.pop(index))
			self.changed = True
			self.refresh(new_index)

	def key_save(self):
		try:
			self.provider.save_groups(self.groups)
		except Exception as e:
			print('[e2m3u2b] unable to save the bouquets: ', e, file=log)
			self.session.open(MessageBox, _('Unable to save the selection. Is the override file damaged?'), MessageBox.TYPE_ERROR, timeout=10)
			return
		self.close(self.changed)

	def key_cancel(self):
		if self.moving:
			self.key_move()
		elif self.changed:
			self.session.openWithCallback(self.cancel_confirmed, MessageBox, _('Really close without saving settings?'))
		else:
			self.close(False)

	def cancel_confirmed(self, result):
		if result:
			self.close(False)


class E2m3u2b_File(Screen):
	skin = get_skin(2, '<widget name="list" position="10,60" size="780,490" scrollbarMode="showOnDemand" />')

	def __init__(self, session, directory):
		Screen.__init__(self, session)
		self.setTitle(_('Select a playlist'))
		self['key_red'] = Button(_('Cancel'))
		self['key_green'] = Button(_('Select'))
		self['list'] = FileList(directory if os.path.isdir(directory) else None, matchingPattern=r'^.*\.([mM]3[uU]8?|gz|xz|zip)$')
		self['actions'] = ActionMap(['OkCancelActions', 'ColorActions'],
			{
				'ok': self.key_ok,
				'green': self.key_ok,
				'red': self.key_cancel,
				'cancel': self.key_cancel,
			}, -2)

	def key_ok(self):
		if self['list'].canDescent():
			self['list'].descent()
		elif self['list'].getFilename():
			self.close(os.path.join(self['list'].getCurrentDirectory() or '/', self['list'].getFilename()))

	def key_cancel(self):
		self.close(None)
