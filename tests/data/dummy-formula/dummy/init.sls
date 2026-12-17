{%- set default_sources = {'module' : 'dummy', 'defaults' : True, 'pillar' : True, 'grains' : ['os_family', 'osfinger']} %}
{%- from "dummy/defaults/load_config.jinja" import config as dummy with context %}

{%- if dummy.use is defined %}

{%- if dummy.use | to_bool %}

dummy-package:
  pkg.installed:
    - name: {{ dummy.pkg }}

dummy-config:
  file.managed:
    - name: {{ dummy.config_file }}
    - source: salt://dummy/files/dummy.conf.jinja
    - template: jinja
    - makedirs: True
    - context: {{ dummy | json }}

dummy-banner:
  dummy.banner:
    - name: {{ dummy.banner_file }}
    - text: {{ dummy.greeting | json }}
    - require:
      - file: dummy-config

dummy-service:
  service.running:
    - name: {{ dummy.service }}
    - enable: True
    - require:
      - pkg: dummy-package
    - watch:
      - file: dummy-config

{%- else %}

dummy-service:
  service.dead:
    - name: {{ dummy.service }}
    - enable: False

dummy-package:
  pkg.removed:
    - name: {{ dummy.pkg }}
    - require:
      - service: dummy-service

dummy-config:
  file.absent:
    - name: {{ dummy.config_dir }}

{%- endif %}

{%- else %}

formula-dummy-is-disabled:
  test.show_notification:
    - text: |
        The dummy formula is disabled for this host
        You could enable it by setting the "use" flag in the pillar

{%- endif %}
