FROM php:8.3-apache

ARG PHP_EXT_INSTALLER_VERSION=2.13.4
ARG PHP_EXT_INSTALLER_SHA256=2f9a863fcf606b8180893334724f6bd5cb1581fbbe168d433432334d250b3161
RUN curl -fsSL "https://github.com/mlocati/docker-php-extension-installer/releases/download/${PHP_EXT_INSTALLER_VERSION}/install-php-extensions" \
        -o /usr/local/bin/install-php-extensions \
    && echo "${PHP_EXT_INSTALLER_SHA256}  /usr/local/bin/install-php-extensions" | sha256sum -c - \
    && chmod 0755 /usr/local/bin/install-php-extensions

RUN install-php-extensions \
    iconv mbstring curl ctype zip gd simplexml dom xml xmlreader \
    intl fileinfo sodium pdo_pgsql pgsql soap exif \
    && a2enmod rewrite

COPY devops/moodle/moodle-recommended.ini /usr/local/etc/php/conf.d/moodle-recommended.ini

ENV APACHE_DOCUMENT_ROOT=/var/www/html/public

RUN sed -ri -e "s!/var/www/html!${APACHE_DOCUMENT_ROOT}!g" \
    /etc/apache2/sites-available/*.conf /etc/apache2/apache2.conf

COPY --from=composer:2 /usr/bin/composer /usr/bin/composer

RUN mkdir -p /var/www/moodledata \
    && chown -R www-data:www-data /var/www/moodledata

COPY devops/moodle/docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
COPY devops/moodle/finish-interrupted-install.php /usr/local/bin/finish-interrupted-install.php
COPY devops/moodle/configure-webservice.php /usr/local/bin/configure-webservice.php
COPY devops/moodle/configure-course-categories.php /usr/local/bin/configure-course-categories.php
COPY devops/moodle/restore-config.php /usr/local/bin/restore-config.php
COPY devops/moodle/check-database.php /usr/local/bin/check-database.php

VOLUME /var/www/moodledata

ENTRYPOINT ["bash", "/usr/local/bin/docker-entrypoint.sh"]

CMD ["apache2-foreground"]
