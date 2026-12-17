#!/usr/bin/env bash
#
# Sesión 15 — aprovisionamiento de una sola vez de la instancia EC2.
#
# Todo lo que una PaaS hacía por ti y ahora es tuyo: instalar un runtime de
# contenedores, crear el sitio de la aplicación, cerrar los puertos que no usas,
# dar a la máquina un colchón de memoria, que los logs no se coman el disco y
# que el stack vuelva tras un reinicio.
#
# Idempotente: seguro ejecutarla dos veces.
#
#     ssh ubuntu@<host> 'bash -s' < deploy/bootstrap.sh
#
# Objetivo: Ubuntu 24.04 LTS en t3.medium (4 GB RAM, >= 30 GB EBS).
#
# Por qué >= 30 GB: las imágenes son ~5 GB (el servicio IA trae torch vía
# sentence-transformers), más el volumen pgvector, más la caché de build de
# Docker. El volumen raíz por defecto de 8 GB se llena en el primer `pull`.

set -euo pipefail

APP_DIR="${APP_DIR:-/opt/estimador}"
APP_USER="${APP_USER:-$(id -un)}"

log() { printf '\n\033[1m[bootstrap]\033[0m %s\n' "$1"; }

# --- 1. Sistema --------------------------------------------------------------
log "Actualizando el sistema"
sudo apt-get update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get upgrade -y -qq

log "Instalando paquetes base"
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
    ca-certificates curl gnupg postgresql-client ufw unattended-upgrades

# --- 2. Docker ---------------------------------------------------------------
# Del repositorio oficial de Docker, no del de Ubuntu: el paquete de la distro va
# retrasado y no trae el plugin `docker compose` v2, que todos los comandos aquí
# asumen.
if ! command -v docker >/dev/null 2>&1; then
    log "Instalando Docker Engine + plugin compose"
    sudo install -m 0755 -d /etc/apt/keyrings
    curl -fsSL https://download.docker.com/linux/ubuntu/gpg \
        | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
    sudo chmod a+r /etc/apt/keyrings/docker.gpg
    echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
https://download.docker.com/linux/ubuntu $(. /etc/os-release && echo "$VERSION_CODENAME") stable" \
        | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
    sudo apt-get update -qq
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq \
        docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
else
    log "Docker ya instalado — saltando"
fi

log "Añadiendo ${APP_USER} al grupo docker"
sudo usermod -aG docker "${APP_USER}"

# --- 3. Rotación de logs -----------------------------------------------------
# Sin esto una máquina longeva con `restart: unless-stopped` y un healthcheck
# cada 30 s llena el disco de logs JSON, y el primer síntoma es Postgres
# negándose a escribir. Es la forma más común de que una VM pequeña muera en
# silencio.
log "Limitando el tamaño de los logs de contenedor"
sudo mkdir -p /etc/docker
sudo tee /etc/docker/daemon.json > /dev/null <<'JSON'
{
  "log-driver": "json-file",
  "log-opts": { "max-size": "10m", "max-file": "3" }
}
JSON
sudo systemctl restart docker

# --- 4. Swap -----------------------------------------------------------------
# 4 GB de RAM alcanzan para CORRER el stack, pero van justos mientras pgvector
# construye sus índices HNSW en la primera migración. El swap convierte un OOM
# kill duro en un minuto lento. Es un colchón, no un sustituto de memoria.
if ! sudo swapon --show | grep -q '/swapfile'; then
    log "Creando un swapfile de 2G"
    sudo fallocate -l 2G /swapfile
    sudo chmod 600 /swapfile
    sudo mkswap /swapfile
    sudo swapon /swapfile
    echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab > /dev/null
else
    log "Swap ya presente — saltando"
fi

# --- 5. Firewall -------------------------------------------------------------
# La SEGUNDA de las dos capas que mantienen privado el servicio IA. La primera
# es el security group de AWS; esta sobrevive a un despiste del security group,
# y un security group sobrevive a un despiste de ufw. Ninguna sola es frontera.
#
# Fíjate en lo que NO se abre: 8000 (servicio IA), 3000 (backend Node), 5432
# (Postgres), 6379 (Redis). Solo se alcanzan desde dentro de la red Docker.
log "Configurando el firewall"
sudo ufw --force reset > /dev/null
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow 22/tcp    comment 'SSH'
sudo ufw allow 80/tcp    comment 'HTTP - Caddy, desafío ACME'
sudo ufw allow 443/tcp   comment 'HTTPS - Caddy'
sudo ufw --force enable

# --- 6. Actualizaciones de seguridad desatendidas ----------------------------
log "Activando actualizaciones de seguridad desatendidas"
echo 'Unattended-Upgrade::Automatic-Reboot "false";' \
    | sudo tee /etc/apt/apt.conf.d/51-no-auto-reboot > /dev/null
sudo systemctl enable --now unattended-upgrades

# --- 7. Directorio de la aplicación ------------------------------------------
log "Preparando ${APP_DIR}"
sudo mkdir -p "${APP_DIR}"
sudo chown "${APP_USER}:${APP_USER}" "${APP_DIR}"

# --- 8. systemd --------------------------------------------------------------
# El sustituto de "la PaaS lo reinicia por ti". Sin esto, un reinicio —
# programado, o un retiro de host de AWS — deja el sistema caído hasta que un
# humano se da cuenta.
if [ -f "${APP_DIR}/deploy/estimator.service" ]; then
    log "Instalando la unit de systemd"
    sudo cp "${APP_DIR}/deploy/estimator.service" /etc/systemd/system/estimator.service
    sudo systemctl daemon-reload
    sudo systemctl enable estimator.service
else
    log "Fichero de unit no encontrado aún — copia el repo a ${APP_DIR}, luego:"
    echo "    sudo cp ${APP_DIR}/deploy/estimator.service /etc/systemd/system/"
    echo "    sudo systemctl daemon-reload && sudo systemctl enable estimator"
fi

cat <<EOF

──────────────────────────────────────────────────────────────────────────────
 Bootstrap completo.

 Siguiente, en este orden:
   1. Sal y vuelve a entrar   (para que el grupo docker aplique en tu shell)
   2. Copia el repo a         ${APP_DIR}
   3. Crea los secretos:      ${APP_DIR}/.env    ->  chmod 600
   4. Restaura el corpus:     scripts/restore_corpus.sh
   5. Arranca:                sudo systemctl start estimator

 El .env NUNCA viene de git. Cópialo con scp y bloquéalo:
   scp .env.prod ${APP_USER}@<host>:${APP_DIR}/.env && ssh … chmod 600 ${APP_DIR}/.env
──────────────────────────────────────────────────────────────────────────────
EOF
