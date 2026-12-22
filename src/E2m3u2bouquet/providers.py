from copy import copy
import os
import time

from Components.ActionMap import ActionMap
from Components.Button import Button
from Components.config import ConfigEnableDisable, ConfigPassword, ConfigSelection, ConfigSelectionNumber, ConfigText, ConfigYesNo, getConfigListEntry
from Components.ConfigList import ConfigListScreen
from Components.FileList import FileList
from Components.Label import Label
from Components.Sources.List import List
from enigma import eTimer
from Screens.ChoiceBox import ChoiceBox
from Screens.MessageBox import MessageBox
from Screens.Screen import Screen
from Tools.Directories import SCOPE_ACTIVE_SKIN, SCOPE_CURRENT_SKIN, resolveFilename
from Tools.LoadPixmap import LoadPixmap
from twisted.internet import threads

from . import _, e2m3u2bouquet, log

ENIGMAPATH = '/etc/enigma2/'
CFGPATH = os.path.join(ENIGMAPATH, 'e2m3u2bouquet/')


def load_icon(name):
    try:
        return LoadPixmap(cached=True, path=resolveFilename(SCOPE_ACTIVE_SKIN, 'icons/{}.png'.format(name)))
    except Exception:
        return LoadPixmap(cached=True, path=resolveFilename(SCOPE_CURRENT_SKIN, 'skin_default/icons/{}.png'.format(name)))


class E2m3u2b_Providers(Screen):
    skin = """
        <screen position="center,center" size="600,500">
            <widget name="key_red" position="0,0" size="140,40" valign="center" halign="center" zPosition="4"  foregroundColor="white" font="Regular;20" transparent="1" shadowColor="background" shadowOffset="-2,-2" />
            <widget name="key_green" position="140,0" size="140,40" valign="center" halign="center" zPosition="4"  foregroundColor="white" font="Regular;20" transparent="1" shadowColor="background" shadowOffset="-2,-2" />
            <ePixmap pixmap="skin_default/buttons/red.png" position="0,0" size="140,40" transparent="1" alphatest="on" />
            <ePixmap pixmap="skin_default/buttons/green.png" position="140,0" size="140,40" transparent="1" alphatest="on" />
            <ePixmap pixmap="skin_default/buttons/yellow.png" position="280,0" size="140,40" transparent="1" alphatest="on" />
            <widget name="key_yellow" position="280,0" size="140,40" valign="center" halign="center" zPosition="4"  foregroundColor="white" font="Regular;20" transparent="1" shadowColor="background" shadowOffset="-2,-2" />
            <ePixmap pixmap="skin_default/buttons/blue.png" position="420,0" size="140,40" transparent="1" alphatest="on" />
            <widget name="key_blue" position="420,0" size="140,40" valign="center" halign="center" zPosition="4"  foregroundColor="white" font="Regular;20" transparent="1" shadowColor="background" shadowOffset="-2,-2" />
            <widget source="list" render="Listbox" position="10,50" size="580,430" scrollbarMode="showOnDemand">
                <convert type="TemplatedMultiContent">
                    {"template": [
                        MultiContentEntryPixmapAlphaTest(pos = (10, 0), size = (32, 32), png = 0),
                        MultiContentEntryText(pos = (47, 0), size = (400, 30), font=0, flags = RT_HALIGN_LEFT|RT_VALIGN_TOP, text = 1),
                        MultiContentEntryText(pos = (450, 0), size = (120, 30), font=0, flags = RT_HALIGN_LEFT|RT_VALIGN_TOP, text = 2),
                        ],
                        "fonts": [gFont("Regular",22)],
                        "itemHeight": 30
                    }
                </convert>
            </widget>
            <widget name="pleasewait" position="10,60" size="580,140" font="Regular;18" halign="center" valign="center" transparent="0" zPosition="5"/>
            <widget name="no_providers" position="10,50" size="580,430" font="Regular;18" zPosition="4" />
        </screen>
        """

    def __init__(self, session):
        Screen.__init__(self, session)
        self.session = session
        self.setTitle(_("IPTV Bouquet Maker - Providers"))
        self.skinName = ['E2m3u2b_Providers', 'AutoBouquetsMaker_HideSections']

        self.closed = False
        self.onClose.append(self.on_close)
        self.drawList = []
        self["list"] = List(self.drawList)

        self.activityTimer = eTimer()
        try:
            self.activityTimer_conn = self.activityTimer.timeout.connect(self.prepare)
        except Exception:
            self.activityTimer.timeout.get().append(self.prepare)

        self["actions"] = ActionMap(["ColorActions", "SetupActions", "MenuActions"],
                                    {
                                        'ok': self.openSelected,
                                        'cancel': self.keyCancel,
                                        'red': self.keyCancel,
                                        'green': self.key_add,
                                        'yellow': self.key_update,
                                        'blue': self.key_groups,
                                        'info': self.key_account,
                                        'menu': self.key_menu
                                    }, -2)
        self["key_red"] = Button(_("Cancel"))
        self["key_green"] = Button(_("Add"))
        self["key_yellow"] = Button(_("Update"))
        self["key_blue"] = Button(_("Bouquets"))

        self["pleasewait"] = Label()
        self['no_providers'] = Label()
        self['no_providers'].setText(_("No providers please add one (use green button) or create config.xml file"))
        self['no_providers'].hide()

        self.onLayoutFinish.append(self.populate)

    def populate(self):
        self["actions"].setEnabled(False)

        self["pleasewait"].setText(_('Please wait...'))
        self.activityTimer.start(1)

    def prepare(self):
        self.activityTimer.stop()

        self.e2m3u2b_config = e2m3u2bouquet.Config()
        if os.path.isfile(os.path.join(e2m3u2bouquet.CFGPATH, 'config.xml')):
            self.e2m3u2b_config.read_config(os.path.join(CFGPATH, 'config.xml'))

        self.refresh()
        self["pleasewait"].hide()
        self["actions"].setEnabled(True)

    def keyCancel(self):
        self.close()

    def key_add(self):
        provider = e2m3u2bouquet.ProviderConfig()
        provider.name = 'New'
        provider.enabled = True

        self.e2m3u2b_config.providers[provider.name] = provider
        self.session.openWithCallback(self.provider_add_callback, E2m3u2b_Providers_Config, self.e2m3u2b_config, provider)

    def get_selected(self):
        current = self['list'].getCurrent()
        return self.e2m3u2b_config.providers.get(current[1]) if current else None

    def openSelected(self):
        provider = self.get_selected()
        if provider:
            self.session.openWithCallback(self.provider_config_callback, E2m3u2b_Providers_Config, self.e2m3u2b_config, provider)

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
            self.session.open(E2m3u2b_Update, None, provider.name, accept_short_playlist)
        elif provider:
            self.session.open(MessageBox, _('This provider is disabled.'), MessageBox.TYPE_INFO, timeout=5)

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
            self.account_name = provider.name
            d = threads.deferToThread(e2m3u2bouquet.Provider(copy(provider)).get_account_info)
            d.addCallbacks(self.show_account, lambda failure: self.show_account(None))

    def show_account(self, info):
        if self.closed:
            return
        if not info:
            text = _('No account information. It is only available for playlists of Xtream Codes servers.')
        else:
            expires = e2m3u2bouquet.to_int(info.get('exp_date'))
            text = '{}\n\n{} {}\n{} {}\n{} {} / {}'.format(
                self.account_name,
                _('Status:'), info.get('status') or '-',
                _('Expires:'), time.strftime('%d.%m.%Y', time.localtime(expires)) if expires else _('never'),
                _('Connections:'), info.get('active_cons') or 0, info.get('max_connections') or '-')
        self.session.open(MessageBox, text, MessageBox.TYPE_INFO)

    def on_close(self):
        self.closed = True

    def buildListEntry(self, provider):
        return (load_icon('lock_on' if provider.enabled else 'lock_off'), str(provider.name), '')

    def refresh(self):
        self.drawList = []

        for key, provider in self.e2m3u2b_config.providers.items():
            self.drawList.append(self.buildListEntry(provider))
        self['list'].setList(self.drawList)

        if not self.e2m3u2b_config.providers:
            self['no_providers'].show()
        else:
            self['no_providers'].hide()

    def provider_config_callback(self):
        self.refresh()

    def provider_add_callback(self):
        if 'New' in self.e2m3u2b_config.providers:
            self.e2m3u2b_config.providers.pop('New', None)
        self.refresh()


class E2m3u2b_Providers_Config(ConfigListScreen, Screen):
    skin = """
    <screen position="center,center" size="600,500">
    <ePixmap pixmap="skin_default/buttons/red.png" position="0,0" size="140,40" transparent="1" alphatest="on" />
    <ePixmap pixmap="skin_default/buttons/green.png" position="140,0" size="140,40" transparent="1" alphatest="on" />
    <ePixmap pixmap="skin_default/buttons/yellow.png" position="280,0" size="140,40" transparent="1" alphatest="on" />
    <ePixmap pixmap="skin_default/buttons/blue.png" position="420,0" size="140,40" transparent="1" alphatest="on" />
    <widget name="key_red" position="0,0" size="140,40" valign="center" halign="center" zPosition="4"  foregroundColor="white" font="Regular;20" transparent="1" shadowColor="background" shadowOffset="-2,-2" />
    <widget name="key_green" position="140,0" size="140,40" valign="center" halign="center" zPosition="4"  foregroundColor="white" font="Regular;20" transparent="1" shadowColor="background" shadowOffset="-2,-2" />
    <widget name="key_yellow" position="280,0" size="140,40" valign="center" halign="center" zPosition="4"  foregroundColor="white" font="Regular;20" transparent="1" shadowColor="background" shadowOffset="-2,-2" />
    <widget name="key_blue" position="420,0" size="140,40" valign="center" halign="center" zPosition="4"  foregroundColor="white" font="Regular;20" transparent="1" shadowColor="background" shadowOffset="-2,-2" />
    <widget name="config" position="10,60" size="590,330" scrollbarMode="showOnDemand" />
    <widget name="description" position="10,410" size="590,80" font="Regular;18" halign="center" valign="top" transparent="0" zPosition="1"/>
    <widget name="pleasewait" position="10,60" size="590,350" font="Regular;18" halign="center" valign="center" transparent="0" zPosition="2"/>
    </screen>"""

    def __init__(self, session, providers_config, provider):
        Screen.__init__(self, session)
        self.session = session
        self.e2m3u2b_config = providers_config
        self.provider = provider

        self.setup_title = _('Provider Configure - {}').format(provider.name)
        self.setTitle(self.setup_title)
        self.skinName = ["E2m3u2b_Providers_Config", "AutoBouquetsMaker_ProvidersSetup"]

        self.onChangedEntry = []
        self.list = []
        ConfigListScreen.__init__(self, self.list, session=self.session, on_change=self.changedEntry)

        self.activityTimer = eTimer()
        try:
            self.activityTimer_conn = self.activityTimer.timeout.connect(self.prepare)
        except Exception:
            self.activityTimer.timeout.get().append(self.prepare)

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

        self['key_red'] = Button(_('Cancel'))
        self['key_green'] = Button(_('Save'))
        self['key_yellow'] = Button(_('Delete'))
        self['key_blue'] = Button(_('File'))
        self['description'] = Label()
        self['pleasewait'] = Label()
        self["config"].onSelectionChanged.append(self.selectionChanged)
        self.onLayoutFinish.append(self.populate)

    def getCurrentDescription(self):
        return self["config"].getCurrent() and len(self["config"].getCurrent()) > 2 and self["config"].getCurrent()[2] or ""

    def selectionChanged(self):
        if self["config"]:
            self["description"].text = self.getCurrentDescription()

    def populate(self):
        self['actions'].setEnabled(False)
        self['pleasewait'].setText(_("Please wait..."))
        self.activityTimer.start(1)

    def prepare(self):
        self.activityTimer.stop()

        self.provider_delete = ConfigYesNo(default=False)
        self.provider_enabled = ConfigYesNo(default=False)
        self.provider_enabled.value = self.provider.enabled
        self.provider_name = ConfigText(default='', fixed_size=False, visible_width=20)
        self.provider_name.value = self.provider.name if self.provider.name != 'New' else ''
        self.provider_settings_level = ConfigSelection(default='simple', choices=[('simple', _('simple')), ('expert', _('expert'))])
        self.provider_settings_level.value = self.provider.settings_level
        self.provider_m3u_url = ConfigText(default='', fixed_size=False, visible_width=20)
        self.provider_m3u_url.value = self.provider.m3u_url
        self.provider_epg_url = ConfigText(default='', fixed_size=False, visible_width=20)
        self.provider_epg_url.value = self.provider.epg_url
        self.provider_username = ConfigText(default='', fixed_size=False)
        self.provider_username.value = self.provider.username
        self.provider_password = ConfigPassword(default='', fixed_size=False)
        self.provider_password.value = self.provider.password
        self.provider_multi_vod = ConfigEnableDisable(default=False)
        self.provider_multi_vod.value = self.provider.multi_vod
        self.provider_picons = ConfigYesNo(default=False)
        self.provider_picons.value = self.provider.picons
        self.provider_bouquet_pos = ConfigSelection(default='bottom', choices=[('bottom', _('bottom')), ('top', _('top'))])
        if self.provider.bouquet_top:
            self.provider_bouquet_pos.value = 'top'
        self.provider_all_bouquet = ConfigYesNo(default=False)
        self.provider_all_bouquet.value = self.provider.all_bouquet
        self.provider_iptv_types = ConfigEnableDisable(default=False)
        self.provider_iptv_types.value = self.provider.iptv_types
        self.provider_streamtype_tv = ConfigSelection(default='', choices=[' ', '1', '4097', '5001', '5002'])
        self.provider_streamtype_tv.value = self.provider.streamtype_tv
        self.provider_streamtype_vod = ConfigSelection(default='', choices=[' ', '4097', '5001', '5002'])
        self.provider_streamtype_vod.value = self.provider.streamtype_vod
        # n.b. first option in stream type choice lists is an intentional single space
        self.provider_sref_override = ConfigEnableDisable(default=False)
        self.provider_sref_override.value = self.provider.sref_override
        self.provider_bouquet_download = ConfigEnableDisable(default=False)
        self.provider_bouquet_download.value = self.provider.bouquet_download

        self.provider_epg_offset = ConfigSelectionNumber(-12, 12, 1, default=0)
        self.provider_epg_offset.value = self.provider.epg_offset
        self.provider_xtream_api = ConfigYesNo(default=False)
        self.provider_xtream_api.value = self.provider.xtream_api
        self.provider_bouquet_folder = ConfigYesNo(default=False)
        self.provider_bouquet_folder.value = self.provider.bouquet_folder
        self.provider_new_bouquet = ConfigYesNo(default=False)
        self.provider_new_bouquet.value = self.provider.new_bouquet
        self.provider_remove_duplicates = ConfigYesNo(default=False)
        self.provider_remove_duplicates.value = self.provider.remove_duplicates
        self.provider_quality_filter = ConfigSelection(default='', choices=[('', _('off')), ('no_sd', _('no SD if available in HD')), ('no_uhd', _('no UHD'))])
        self.provider_quality_filter.value = self.provider.quality_filter
        self.provider_exclude_regex = ConfigText(default='', fixed_size=False, visible_width=20)
        self.provider_exclude_regex.value = self.provider.exclude_regex
        self.provider_dvb_epg = ConfigYesNo(default=False)
        self.provider_dvb_epg.value = self.provider.dvb_epg
        self.provider_epg_match = ConfigYesNo(default=False)
        self.provider_epg_match.value = self.provider.epg_match
        self.provider_epg_countries = ConfigText(default='', fixed_size=False, visible_width=20)
        self.provider_epg_countries.value = self.provider.epg_countries
        self.provider_clean_names = ConfigSelection(default='', choices=[('', _('off')), ('country', _('country')), ('quality', _('quality')), ('all', _('country and quality'))])
        self.provider_clean_names.value = self.provider.clean_names
        self.provider_name_rules = ConfigText(default='', fixed_size=False, visible_width=20)
        self.provider_name_rules.value = self.provider.name_rules
        self.create_setup()
        self['pleasewait'].hide()
        self['actions'].setEnabled(True)

    def create_setup(self):
        self.editListEntry = None
        self.list = []

        self.list.append(getConfigListEntry(_('Name:'), self.provider_name, _('Provider name')))
        self.list.append(getConfigListEntry(_('Delete:'), self.provider_delete, _('Delete provider {}').format(self.provider.name)))
        if not self.provider_delete.value:
            self.list.append(getConfigListEntry(_('Enabled:'), self.provider_enabled, _('Enable provider {}').format(self.provider.name)))
            if self.provider_enabled.value:
                self.list.append(getConfigListEntry(_('Setup mode:'), self.provider_settings_level, _('Choose level of settings. Expert shows all options')))
                if not self.provider.provider_hide_urls:
                    self.list.append(getConfigListEntry('M3U url:', self.provider_m3u_url, _('Address of the playlist or the path of a file on the receiver, also packed (gz, xz, zip). Press the blue key to select a file. USERNAME & PASSWORD will be replaced by values below')))
                    self.list.append(getConfigListEntry('EPG url:', self.provider_epg_url, _('Address of the EPG, leave it empty to use the one of the playlist. USERNAME & PASSWORD will be replaced by values below')))
                self.list.append(getConfigListEntry(_('Username:'), self.provider_username, _('If set will replace USERNAME placeholder in urls')))
                self.list.append(getConfigListEntry(_('Password:'), self.provider_password, _('If set will replace PASSWORD placeholder in urls')))
                self.list.append(getConfigListEntry('Multi VOD:', self.provider_multi_vod, _('Enable to create multiple VOD bouquets rather than single VOD bouquet')))
                self.list.append(getConfigListEntry('Picons:', self.provider_picons, _('Automatically download Picons')))
                self.list.append(getConfigListEntry(_("IPTV bouquet position"), self.provider_bouquet_pos, _('Select where to place IPTV bouquets ')))
                self.list.append(getConfigListEntry(_('Create all channels bouquet:'), self.provider_all_bouquet, _('Create a bouquet containing all channels')))
                self.list.append(getConfigListEntry(_('Use Xtream API:'), self.provider_xtream_api, _('Faster with large playlists of Xtream Codes servers (address with get.php). Live channels and movies only, series need the playlist. If it fails the playlist is used')))
                self.list.append(getConfigListEntry(_('Bouquets in one folder:'), self.provider_bouquet_folder, _('Put all bouquets of this provider into one bouquet')))
                self.list.append(getConfigListEntry(_('Bouquet with new channels:'), self.provider_new_bouquet, _('Create a bouquet with the channels the provider has added in the last 7 days')))
                self.list.append(getConfigListEntry(_('EPG and picon of satellite channels:'), self.provider_dvb_epg, _('Channels with the same name as a satellite, cable or terrestrial channel in your bouquets use its EPG and picon. Such channels are not part of the EPG import')))
                self.list.append(getConfigListEntry(_('Find the EPG by name:'), self.provider_epg_match, _('Find the EPG of channels whose id is missing or wrong by their name. The start of the EPG file is downloaded for this')))
                if self.provider_dvb_epg.value or self.provider_epg_match.value:
                    self.list.append(getConfigListEntry(_('Countries for the EPG:'), self.provider_epg_countries, _('Countries of your satellite channels, e.g. DE, AT. Leave it empty to use the ones of the language of the receiver')))
                self.list.append(getConfigListEntry(_('Remove from the names:'), self.provider_clean_names, _('Shorten the names of the channels: "DE: RTL HD" becomes "RTL HD", "DE: RTL" or "RTL". The quality stays if a bouquet has a channel in several qualities')))
                if self.provider_settings_level.value == 'expert':
                    self.list.append(getConfigListEntry(_('All IPTV type:'), self.provider_iptv_types, _('Normally should be left disabled. Setting to enabled may allow recording on some boxes. If you playback issues (e.g. stuttering on channels) set back to disabled')))
                    self.list.append(getConfigListEntry(_('TV Stream Type:'), self.provider_streamtype_tv, _('Stream type for TV services')))
                    self.list.append(getConfigListEntry(_('VOD Stream Type:'), self.provider_streamtype_vod, _('Stream type for VOD services')))
                    self.list.append(getConfigListEntry(_("Override service refs"), self.provider_sref_override, _('Should be left disabled unless you need to use the override.xml to override service refs (e.g. for DVB to IPTV EPG mapping)')))
                    self.list.append(getConfigListEntry(_("Check providers bouquet"), self.provider_bouquet_download, _('Enable this option to check and use providers custom service refs')))
                    self.list.append(getConfigListEntry(_('EPG time offset:'), self.provider_epg_offset, _('Hours to add to the times of the EPG if all programmes are shown too early or too late')))
                    self.list.append(getConfigListEntry(_('Remove duplicate channels:'), self.provider_remove_duplicates, _('Keep only the first of several channels with the same name in a bouquet')))
                    self.list.append(getConfigListEntry(_('Quality filter:'), self.provider_quality_filter, _('Remove SD channels if the same bouquet contains them in HD or UHD, or remove all UHD channels')))
                    self.list.append(getConfigListEntry(_('Remove channels (regex):'), self.provider_exclude_regex, _('Live channels are removed if their name matches this regular expression, e.g. ^###|PPV')))
                    self.list.append(getConfigListEntry(_('Replace in names (regex):'), self.provider_name_rules, _('Regular expression=>new text, several separated by ;; e.g. ^VIP =>;;Fernsehen=>TV')))

        self['config'].list = self.list
        self['config'].setList(self.list)

    def changedEntry(self):
        self.item = self['config'].getCurrent()
        for x in self.onChangedEntry:
            # for summary desc
            x()
        try:
            # if an option is changed that has additional config options show or hide these options
            if isinstance(self['config'].getCurrent()[1], ConfigYesNo) or isinstance(self['config'].getCurrent()[1], ConfigSelection):
                self.create_setup()
        except Exception:
            pass

    def is_updating(self):
        """The files of a provider must not be changed while an update writes them"""
        if e2m3u2bouquet.Status.is_running:
            self.session.open(MessageBox, _("Update still in progress. Please wait."), MessageBox.TYPE_ERROR, timeout=10)
        return e2m3u2bouquet.Status.is_running

    def keySave(self):
        if self.is_updating():
            return
        previous_name = self.provider.name
        previous_file_name = self.get_file_name()

        # if delete is set to true or empty name show message box to confirm deletion
        if self.provider_name.value == '' or self.provider_delete.value:
            self.session.openWithCallback(self.delete_confirm, MessageBox, _('Confirm deletion of provider {}').format(previous_name))
            return
        self.provider.enabled = self.provider_enabled.value
        self.provider.name = self.provider_name.value
        self.provider.settings_level = self.provider_settings_level.value
        self.provider.m3u_url = self.provider_m3u_url.value
        self.provider.epg_url = self.provider_epg_url.value
        self.provider.username = self.provider_username.value
        self.provider.password = self.provider_password.value
        self.provider.multi_vod = self.provider_multi_vod.value
        self.provider.picons = self.provider_picons.value
        if self.provider_bouquet_pos.value == 'top':
            self.provider.bouquet_top = True
        else:
            self.provider.bouquet_top = False
        self.provider.all_bouquet = self.provider_all_bouquet.value
        self.provider.iptv_types = self.provider_iptv_types.value
        self.provider.streamtype_tv = self.provider_streamtype_tv.value.strip()
        self.provider.streamtype_vod = self.provider_streamtype_vod.value.strip()
        self.provider.sref_override = self.provider_sref_override.value
        self.provider.bouquet_download = self.provider_bouquet_download.value
        self.provider.epg_offset = self.provider_epg_offset.value
        self.provider.xtream_api = self.provider_xtream_api.value
        self.provider.bouquet_folder = self.provider_bouquet_folder.value
        self.provider.new_bouquet = self.provider_new_bouquet.value
        self.provider.remove_duplicates = self.provider_remove_duplicates.value
        self.provider.quality_filter = self.provider_quality_filter.value
        self.provider.exclude_regex = self.provider_exclude_regex.value
        self.provider.dvb_epg = self.provider_dvb_epg.value
        self.provider.epg_match = self.provider_epg_match.value
        self.provider.epg_countries = self.provider_epg_countries.value.strip()
        self.provider.clean_names = self.provider_clean_names.value
        self.provider.name_rules = self.provider_name_rules.value

        # disable provider if no m3u url
        if not self.provider_m3u_url.value:
            self.provider.enabled = False

        if self.provider_name.value != '' and self.provider_name.value != previous_name:
            # update provider dict key if name changed
            self.e2m3u2b_config.providers[self.provider_name.value] = self.e2m3u2b_config.providers.pop(previous_name)
            print('[e2m3u2b] Provider {} updated'.format(self.provider_name.value), file=log)
            if previous_name != 'New':
                self.change_files(e2m3u2bouquet.rename_provider_files, previous_file_name, self.get_file_name())

        # save xml config
        self.e2m3u2b_config.write_config()
        self.close()

    def cancelConfirm(self, result):
        if not result:
            return
        for x in self['config'].list:
            x[1].cancel()
        self.close()

    def keyCancel(self):
        self.close()

        # TODO detect if provider config screen is closed without saving
        #if self['config'].isChanged():
        #    self.session.openWithCallback(self.cancelConfirm, MessageBox, 'Really close without saving settings?')
        #else:
        #    self.close()

    def key_file(self):
        if self.provider.provider_hide_urls:
            return
        path = e2m3u2bouquet.get_local_path(self.provider_m3u_url.value)
        self.session.openWithCallback(self.file_callback, E2m3u2b_File, os.path.dirname(path) if path else '/media/')

    def file_callback(self, path=None):
        if path:
            self.provider_m3u_url.value = path
            self.create_setup()

    def key_delete(self):
        self.session.openWithCallback(self.delete_confirm, MessageBox, _('Confirm deletion of provider {}').format(self.provider.name))

    def get_file_name(self):
        return e2m3u2bouquet.get_safe_filename(self.provider.name, 'provider{}'.format(self.provider.num))

    def change_files(self, function, *args):
        try:
            function(*args)
            e2m3u2bouquet.reload_bouquets()
        except OSError as e:
            print('[e2m3u2b] unable to change the files of the provider: ', e, file=log)

    def delete_confirm(self, result):
        if not result or self.is_updating():
            return
        if self.provider.name != 'New':
            self.change_files(e2m3u2bouquet.remove_provider_files, self.get_file_name())
        print('[e2m3u2b] Provider {} delete'.format(self.provider.name), file=log)
        self.e2m3u2b_config.providers.pop(self.provider.name, None)
        self.e2m3u2b_config.write_config()
        self.close()


class E2m3u2b_Groups(Screen):
    skin = """
    <screen position="center,center" size="600,500">
    <ePixmap pixmap="skin_default/buttons/red.png" position="0,0" size="140,40" transparent="1" alphatest="on" />
    <ePixmap pixmap="skin_default/buttons/green.png" position="140,0" size="140,40" transparent="1" alphatest="on" />
    <ePixmap pixmap="skin_default/buttons/yellow.png" position="280,0" size="140,40" transparent="1" alphatest="on" />
    <ePixmap pixmap="skin_default/buttons/blue.png" position="420,0" size="140,40" transparent="1" alphatest="on" />
    <widget name="key_red" position="0,0" size="140,40" valign="center" halign="center" zPosition="4" foregroundColor="white" font="Regular;20" transparent="1" shadowColor="background" shadowOffset="-2,-2" />
    <widget name="key_green" position="140,0" size="140,40" valign="center" halign="center" zPosition="4" foregroundColor="white" font="Regular;20" transparent="1" shadowColor="background" shadowOffset="-2,-2" />
    <widget name="key_yellow" position="280,0" size="140,40" valign="center" halign="center" zPosition="4" foregroundColor="white" font="Regular;20" transparent="1" shadowColor="background" shadowOffset="-2,-2" />
    <widget name="key_blue" position="420,0" size="140,40" valign="center" halign="center" zPosition="4" foregroundColor="white" font="Regular;20" transparent="1" shadowColor="background" shadowOffset="-2,-2" />
    <widget source="list" render="Listbox" position="10,50" size="580,390" scrollbarMode="showOnDemand">
        <convert type="TemplatedMultiContent">
            {"template": [
                MultiContentEntryPixmapAlphaTest(pos = (10, 0), size = (32, 32), png = 0),
                MultiContentEntryText(pos = (47, 0), size = (520, 30), font=0, flags = RT_HALIGN_LEFT|RT_VALIGN_TOP, text = 1),
                ],
                "fonts": [gFont("Regular",22)],
                "itemHeight": 30
            }
        </convert>
    </widget>
    <widget name="status" position="10,450" size="580,40" font="Regular;18" halign="center" valign="center" />
    </screen>"""

    def __init__(self, session, provider_config):
        Screen.__init__(self, session)
        self.setTitle(_('Select bouquets - {}').format(provider_config.name))
        # a copy, the urls get the login
        self.provider = e2m3u2bouquet.Provider(copy(provider_config))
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
        self.onClose.append(self.on_close)
        self.onFirstExecBegin.append(self.load)

    def on_close(self):
        self.closed = True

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
        if first != last and len(set(group['vod'] for group in self.groups[first:last + 1])) == 1:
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
    skin = """
    <screen position="center,center" size="600,500">
    <ePixmap pixmap="skin_default/buttons/red.png" position="0,0" size="140,40" transparent="1" alphatest="on" />
    <ePixmap pixmap="skin_default/buttons/green.png" position="140,0" size="140,40" transparent="1" alphatest="on" />
    <widget name="key_red" position="0,0" size="140,40" valign="center" halign="center" zPosition="4" foregroundColor="white" font="Regular;20" transparent="1" shadowColor="background" shadowOffset="-2,-2" />
    <widget name="key_green" position="140,0" size="140,40" valign="center" halign="center" zPosition="4" foregroundColor="white" font="Regular;20" transparent="1" shadowColor="background" shadowOffset="-2,-2" />
    <widget name="list" position="10,50" size="580,430" scrollbarMode="showOnDemand" />
    </screen>"""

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
