# grown-up modules
import logging
import os
import sys

import docker

import compose.cli.command

# local modules
from irods_testing_environment import archive, context, irods_config, services, test_utils, tls_setup

if __name__ == "__main__":
    import argparse
    import textwrap

    import cli
    from irods_testing_environment import logs

    parser = argparse.ArgumentParser(description='Run iRODS tests in a consistent environment.')

    cli.add_common_args(parser)
    cli.add_compose_args(parser)
    cli.add_irods_package_args(parser)
    cli.add_irods_setup_args(parser)
    cli.add_irods_test_args(parser)

    parser.add_argument(
        '--upgrade-package-directory',
        metavar='PATH_TO_DIRECTORY_WITH_PACKAGES',
        dest='upgrade_package_directory',
        help=textwrap.dedent('''\
                            Path to local directory which contains iRODS packages to upgrade previously installed \
                            packages. If neither this or --upgrade-package-version are specified, packages will not \
                            be upgraded.'''),
    )

    parser.add_argument(
        '--upgrade-package-version',
        metavar='PACKAGE_VERSION_TO_DOWNLOAD',
        dest='upgrade_package_version',
        help=textwrap.dedent('''\
                            Version of official iRODS packages to download and install, upgrading previously installed \
                            packages. If neither this or --upgrade-package-directory are specified, packages will not \
                            be upgraded.'''),
    )

    parser.add_argument(
        '--use-setup-script-for-upgrade',
        dest='use_setup_irods_script',
        action='store_true',
        help=textwrap.dedent('''\
                            Use setup_irods.py to perform the server upgrade. If neither --upgrade-package-directory \
                            or --upgrade-package-version are specified, this option is ignored.'''),
    )

    parser.add_argument(
        '--skip-objectid-sequence-bump',
        dest='increase_objectid_sequence',
        action='store_false',
        help=textwrap.dedent('''\
                            Avoid increasing the objectid sequence number when setting up the database.'''),
    )

    args = parser.parse_args()

    if not args.package_version and not args.install_packages:
        print('--irods-package-version is required when using --use-static-image')
        exit(1)

    if args.package_directory and args.package_version:
        print('--irods-package-directory and --irods-package-version are incompatible')
        exit(1)

    if args.upgrade_package_directory and args.upgrade_package_version:
        print('--upgrade-package-directory and --upgrade-package-version are incompatible')
        sys.exit(1)

    project_directory = os.path.abspath(args.project_directory or os.getcwd())

    if not args.install_packages:
        os.environ['dockerfile'] = 'release.Dockerfile'
        if args.package_version:
            os.environ['irods_package_version'] = args.package_version

    ctx = context.context(docker.from_env(use_ssh_client=True),
                          compose.cli.command.get_project(
                              project_dir=project_directory,
                              project_name=args.project_name))

    job_name = test_utils.job_name(ctx.compose_project.name, args.job_name)

    if args.output_directory:
        dirname = args.output_directory
    else:
        import tempfile
        dirname = tempfile.mkdtemp(prefix=job_name)

    output_directory = test_utils.make_output_directory(dirname, job_name)

    logs.configure(args.verbosity, os.path.join(output_directory, 'script_output.log'))

    rc = 0

    containers = None

    try:
        consumer_count = 0
        if args.do_setup:
            # Bring up the services
            logging.debug('bringing up project [{}]'.format(ctx.compose_project.name))
            services.create_topologies(ctx,
                                       zone_count=args.executor_count,
                                       externals_directory=args.irods_externals_package_directory,
                                       package_directory=args.package_directory,
                                       package_version=args.package_version,
                                       odbc_driver=args.odbc_driver,
                                       consumer_count=consumer_count,
                                       install_packages=args.install_packages,
                                       do_unattended_install=args.do_unattended_install,
                                       increase_objectid_sequence=args.increase_objectid_sequence)

            # Configure the containers for running iRODS automated tests
            logging.info('configuring iRODS containers for testing')
            irods_config.configure_irods_testing(ctx.docker_client, ctx.compose_project)

        # Get the container on which the command is to be executed
        containers = [
            ctx.docker_client.containers.get(
                context.container_name(ctx.compose_project.name,
                                       context.irods_catalog_provider_service(),
                                       service_instance=i + 1)
                )
            for i in range(args.executor_count)
        ]
        logging.debug('got containers to run on [{}]'.format(container.name for container in containers))

        if args.upgrade_package_directory or args.upgrade_package_version:
            # Log the iRODS commit ID before upgrade.
            logging.error("upgrading iRODS packages from current version...")  # noqa: LOG015
            cli.log_irods_version_and_commit_id(containers[0])
            services.upgrade_irods_packages(
                ctx,
                zone_count=args.executor_count,
                package_directory=args.upgrade_package_directory,
                package_version=args.upgrade_package_version,
                consumer_count=consumer_count,
                use_setup_irods_script=args.use_setup_irods_script,
                is_unattended_install=args.do_unattended_install,
            )
            # Log the new SHA and version after upgrade.
            logging.error("iRODS packages upgraded")  # noqa: LOG015
            cli.log_irods_version_and_commit_id(containers[0])

        options = ['--xml_output']

        if args.use_tls:
            options.append('--use_ssl')
            if args.do_setup:
                tls_setup.configure_tls_in_zone(ctx.docker_client, ctx.compose_project)

        rc = test_utils.run_specific_tests(containers, args.tests, [options] * args.executor_count, args.fail_fast)

    except Exception as e:
        logging.critical(e)

        raise

    finally:
        if containers:
            # Just grab the version and sha from the first container since they are all running the same thing.
            cli.log_irods_version_and_commit_id(containers[0])

        # TODO(#286): Replace use of root logger
        logging.error("message:[%s]", args.job_message)  # noqa: LOG015

        if args.save_logs:
            try:
                logging.error('collecting logs [{}]'.format(output_directory))

                # collect the usual logs
                logs.collect_logs(ctx.docker_client, ctx.irods_containers(), output_directory)

                # and then the test reports
                archive.collect_files_from_containers(ctx.docker_client,
                                                      ctx.irods_containers(),
                                                      [os.path.join(context.irods_home(), 'test-reports')],
                                                      output_directory)

            except Exception as e:
                logging.error(e)
                logging.error('failed to collect some log files')

                if rc == 0:
                    rc = 1


        if args.cleanup_containers:
            ctx.compose_project.down(include_volumes=True, remove_image_type=False)

    exit(rc)
