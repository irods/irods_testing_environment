"""Utility functions for managing Docker Compose services and setting up iRODS topologies."""

import logging
import os
import pathlib

from . import context, irods_setup, tls_setup
from .install import install


def create_topologies(ctx,
                      zone_count,
                      externals_directory=None,
                      package_directory=None,
                      package_version=None,
                      odbc_driver=None,
                      zone_name='tempZone',
                      consumer_count=0,
                      install_packages=True,
                      **kwargs):
    """Create several generic topologies of iRODS servers with the given inputs.

    This is a convenience function for standing up multiple, identical iRODS Zones with the
    default setup parameters.

    Arguments:
    ctx -- context object which holds the Docker client and Compose project information
    zone_count -- number of identical zones to scale up to
    externals_directory -- path to directory in which iRODS externals packages are housed
    package_directory -- path to directory in which iRODS packages are housed
    package_version -- version tag for official iRODS packages to download and install
    odbc_driver -- path to archive file containing an ODBC driver to use with iRODS CSP
    consumer_count -- number of iRODS Catalog Service Consumers to create and set up for each
                      Zone
    """
    ctx.compose_project.build()
    ctx.compose_project.up(scale_override={
        context.irods_catalog_database_service(): zone_count,
        context.irods_catalog_provider_service(): zone_count,
        context.irods_catalog_consumer_service(): consumer_count * zone_count
    })

    if install_packages:
        install.make_installer(ctx.platform_name()).install_irods_packages(
                ctx,
                externals_directory=externals_directory,
                package_directory=package_directory,
                package_version=package_version)

    zone_names = [zone_name for i in range(zone_count)]

    # This should generate a list of identical zone infos
    zone_info_list = irods_setup.get_info_for_zones(ctx, zone_names, consumer_count)

    if kwargs.get("use_tls", False):
        # The testing environment is using a self-signed certificate, so the certificate, key, and dhparams should be
        # generated ONCE and copied to each server.
        key, key_file = tls_setup.generate_tls_certificate_key()
        cert_file = tls_setup.generate_tls_self_signed_certificate(key)
        dhparams_file = tls_setup.generate_tls_dh_params()
        kwargs["path_to_key_file_on_host"] = key_file
        kwargs["path_to_cert_file_on_host"] = cert_file
        kwargs["path_to_dhparams_file_on_host"] = dhparams_file

    try:
        irods_setup.setup_irods_zones(ctx, zone_info_list, odbc_driver=odbc_driver, **kwargs)

    finally:
        if kwargs.get("use_tls", False):
            pathlib.Path(key_file).unlink()
            pathlib.Path(cert_file).unlink()
            pathlib.Path(dhparams_file).unlink()


def create_topology(ctx,
                    externals_directory=None,
                    package_directory=None,
                    package_version=None,
                    odbc_driver=None,
                    consumer_count=0,
                    install_packages=True,
                    **kwargs):
    """Create a generic topology of iRODS servers with the given inputs.

    This is a convenience function for standing up an iRODS Zone with the default
    setup parameters.

    Arguments:
    ctx -- context object which holds the Docker client and Compose project information
    externals_directory -- path to directory in which iRODS externals packages are housed
    package_directory -- path to directory in which iRODS packages are housed
    package_version -- version tag for official iRODS packages to download and install
    odbc_driver -- path to archive file containing an ODBC driver to use with iRODS CSP
    consumer_count -- number of iRODS Catalog Service Consumers to create and set up for the
                      Zone
    """
    return create_topologies(ctx,
                             zone_count=1,
                             externals_directory=externals_directory,
                             package_directory=package_directory,
                             package_version=package_version,
                             odbc_driver=odbc_driver,
                             consumer_count=consumer_count,
                             install_packages=install_packages,
                             **kwargs)


def clone_repository_to_container(container,
                                  repo_name,
                                  url_base='https://github.com/irods',
                                  branch=None,
                                  destination_directory=None):
    """Clone the specified git repository to the specified container.

    Arguments:
    container -- target container on which the test script will run
    repo_name -- name of the git repo
    url_base -- base of the git URL from which the repository will be cloned
    branch -- branch name to checkout in the cloned repository
    destination_directory -- path on local filesystem to which git repository will be cloned
    """
    import tempfile
    from git import Repo

    from . import archive

    url = os.path.join(url_base, '.'.join([repo_name, 'git']))

    repo_path = os.path.abspath(os.path.join(
                    destination_directory or tempfile.mkdtemp(),
                    repo_name))

    Repo.clone_from(url=url, to_path=repo_path, branch=branch)

    archive.copy_archive_to_container(container,
                                      archive.create_archive(
                                            [os.path.abspath(repo_path)], repo_name))

    return repo_path


def upgrade_irods_packages(
    ctx,
    zone_count,
    package_directory=None,
    package_version=None,
    zone_name='tempZone',
    consumer_count=0,
    use_setup_irods_script=False,
    is_unattended_install=False,
):
    """
    Upgrade existing iRODS packages on the specified, identically-named iRODS Zones.

    This is a convenience function for upgrading iRODS packages on multiple iRODS Zones.

    Args:
        ctx: context object which holds the Docker client and Compose project information
        zone_count: number of identical zones to scale up to
        package_directory: path to directory in which iRODS packages are housed
        package_version: version tag for official iRODS packages to download and install
        zone_name: the Zone name shared by all the iRODS Zones
        consumer_count: number of iRODS Catalog Service Consumers to create and set up for each Zone
        use_setup_irods_script: use scripts/setup_irods.py to perform upgrade
        is_unattended_install: indicates whether the server was initially setup via the unattended install code path
    """
    install.make_installer(ctx.platform_name()).install_irods_packages(
        ctx,
        package_directory=package_directory,
        package_version=package_version,
    )

    zone_names = [zone_name for i in range(zone_count)]

    # This should generate a list of identical zone infos
    zone_info_list = irods_setup.get_info_for_zones(ctx, zone_names, consumer_count)

    irods_setup.upgrade_irods_zones(ctx, zone_info_list, use_setup_irods_script, is_unattended_install)
