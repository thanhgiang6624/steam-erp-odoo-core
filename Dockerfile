FROM odoo:17.0

USER root

RUN pip3 install --no-cache-dir \
    requests \
    pydantic \
    "qrcode[pil]"

COPY ./odoo.conf /etc/odoo/odoo.conf
COPY ./addons /mnt/extra-addons

RUN chown odoo:odoo /etc/odoo/odoo.conf \
    && chown -R odoo:odoo /mnt/extra-addons

USER odoo

EXPOSE 8069 8072
