# syntax=docker/dockerfile:1.7

# Versiones fijadas: no se usa la etiqueta "latest".
ARG PHP_VERSION=8.4.14
ARG COMPOSER_VERSION=2.8.12
ARG PHP_EXT_INSTALLER_VERSION=2.13.4

FROM composer:${COMPOSER_VERSION} AS composer

# Espejo público de imágenes oficiales: evita el límite de descarga de Docker Hub sin usar "latest".
FROM public.ecr.aws/docker/library/php:${PHP_VERSION}-fpm-bookworm

# Redeclarado para poder usarlo dentro de este stage.
ARG PHP_EXT_INSTALLER_VERSION

LABEL org.opencontainers.image.title="invoice-processing/app" \
      org.opencontainers.image.description="PHP-FPM runtime for the invoice processing platform"

ENV DEBIAN_FRONTEND=noninteractive \
    COMPOSER_ALLOW_SUPERUSER=1 \
    COMPOSER_HOME=/tmp/composer \
    COMPOSER_NO_INTERACTION=1

# Dependencias de sistema mínimas para Composer y las extensiones PHP requeridas.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        curl \
        git \
        unzip \
        libzip-dev \
    && rm -rf /var/lib/apt/lists/*

# Instalador de extensiones PHP fijado por versión (no latest).
RUN curl -fsSL \
        "https://github.com/mlocati/docker-php-extension-installer/releases/download/${PHP_EXT_INSTALLER_VERSION}/install-php-extensions" \
        -o /usr/local/bin/install-php-extensions \
    && chmod +x /usr/local/bin/install-php-extensions \
    && install-php-extensions \
        pdo_mysql \
        bcmath \
        redis \
        zip \
        opcache

# Composer se copia desde una imagen con versión fijada.
COPY --from=composer /usr/bin/composer /usr/local/bin/composer

# Pool FPM preparado para concurrencia y para recibir variables de entorno del contenedor.
COPY docker/php/www.conf /usr/local/etc/php-fpm.d/www.conf

# php.ini explícito: límites CLI/FPM y OPcache ajustados al entorno de contenedor.
COPY docker/php/php.ini /usr/local/etc/php/php.ini

WORKDIR /var/www/html

RUN mkdir -p storage/framework/cache/data \
             storage/framework/sessions \
             storage/framework/views \
             bootstrap/cache \
    && chown -R www-data:www-data storage bootstrap/cache

USER www-data

EXPOSE 9000

# Comprueba que el bootstrap de Laravel sigue siendo capaz de arrancar.
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["php", "artisan", "--version"]
