from re import search
from setuptools import setup
import setup_translate

pkg = 'Extensions.E2m3u2bouquet'
with open('E2m3u2bouquet/__init__.py', encoding='utf-8') as f:
    version = search(r'__version__ = "([^"]+)"', f.read()).group(1)  # The version is only kept there.

setup(name='enigma2-plugin-extensions-e2m3u2bouquet',
       version=version,
       description="Creates Enigma2 bouquets, picons and the EPG import sources from the m3u playlists of IPTV providers.",
       package_dir={pkg: 'E2m3u2bouquet'},
       packages=[pkg],
       package_data={pkg: ['images/*.png', '*.xml', 'locale/*/LC_MESSAGES/*.mo']},
       cmdclass=setup_translate.cmdclass,  # for translation
      )
