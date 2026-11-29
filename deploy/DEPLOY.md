# Despliegue de ReyBasar (servidor 157.245.243.226)

Mismo esquema que la caja: app en `/srv/reybasar/app` (usuario `reybasar`), puerto 8020,
configuración en `/etc/reybasar/reybasar.env`, datos en `/srv/reybasar/data`, fotos en `/srv/reybasar/media`.

## Actualizar (después de la primera vez)
Como root (el usuario `reybasar` no tiene llave SSH de GitHub; root sí):

    cd /srv/reybasar/app && git -c safe.directory='*' pull && chown -R reybasar:reybasar /srv/reybasar/app && sudo -u reybasar .venv/bin/pip install -q -r requirements.txt && systemctl restart reybasar

Antes de un cambio grande, respaldo manual de la base:

    sqlite3 /srv/reybasar/data/reybasar.db ".backup '/srv/reybasar/respaldos/antes-XXXX.db'"

La URL del admin en producción se define con REYBASAR_ADMIN_PATH en /etc/reybasar/reybasar.env (no se guarda en el repo).
