"""The enclave images an order runs are the images the agent pulled for its
image tree, and its tested LAS the LAS a passed integration test ran, found
again by their image IDs (etny-node.py __start_enclave_environment,
__enclave_images_reused, __pull_enclave_images, __image_id_read,
__tested_las, __tested_las_kept, __keep_tested_las, __run_integration_test;
utils.enclave_image_record, record_enclave_image_tree). The images are the
three of the form under localhost:5000; the registry runs from the ID of
its digest (REGISTRY_IMAGE), kept across process starts
(REGISTRY_ID_FILE); every compose run names the agent's project; a
reference follows `--`; the images of the trees that leave the record are
removed by name and ID, never pruned, and what a drop could not remove is
tried again (__drop_enclave_images). The agent's start removes the
containers and networks of the compose projects of orders' folders and of
no other project (terminate_stale_enclave_containers,
remove_order_folder_projects). Every docker command has a time limit,
and an environment's start a deadline. Driven on an EtnyPoXNode built
without __init__ whose commands act on Docker, a model of the docker daemon
and of docker-compose, through the agent's command runners: no docker, no
chain. What these tests show is the same on Windows and on POSIX."""
import contextlib
import copy
import hashlib
import importlib.util
import json
import logging
import os
import re
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import capability
import compose_form
import matching_rules
import utils
from store_standin import ORDER_STORE, TEST_STORE, AdminStore, without_users

NODE = Path(__file__).resolve().parents[1]
REGISTRY = "localhost:5000/"
LAS = "localhost:5000/etny-las:latest"
SECURELOCK = "localhost:5000/etny-securelock:latest"
TRUSTEDZONE = "localhost:5000/etny-trustedzone:latest"
REFERENCES = {"las": LAS, "etny-securelock": SECURELOCK, "etny-trustedzone": TRUSTEDZONE}
TREE_A = "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi"
TREE_B = "bafybeihkoviema7g3gxyt6la7vd5ho32ictqbilu3wnlo3rs7ewhnp7lly"
TREE_C = "QmbmhTNmjQbQQRwMpdUZbbVvd3Q3u1qFSRjEYEsXYAKWxN"
TREE_D = "QmNggKcVmmvH8AkrxjrCJmikee8XuxzKdTnwG8E9NxjJsS"
TREE_COMPOSE = "QmT7h7TvJb9Ww4BnYSanmPWP2YrfHR9WDWMcEbNTfWedHE"
NAME = "etny-pynithy"
OTHER_NAME = "etny-nodenithy"
# The form of an argument docker looks up as an image ID alone: docker refuses
# `sha256` as a repository name, so no image name has it.
DOCKER_ID = re.compile(r"sha256:[0-9a-f]{64}")
# The command that exits 0 only where the daemon answers.
DOCKER_VERSION = ["docker", "version", "--format", "{{.Server.Version}}"]
# The ID of registry:2 for amd64, the stock registry: `docker image inspect`
# of registry@sha256:<its hex> prints it; on docker 29.9.2's containerd image
# store an image's ID is the digest of its manifest.
STOCK_REGISTRY = "sha256:a3d8aaa63ed8681a604f1dea0aa03f100d5895b6a58ace528858a7b332415373"
# The object store's image as a node holds it: under the tag of the
# object store's earlier compose, at the digest its compose names (its ID on
# the containerd store).
STORE_ID = "sha256:19fa0d065ec0673bc6016d9fe108a0010ccb4a44d9eda0eb65895e6977a8bc2d"
STORE_TAG = ("registry.ethernity.cloud:443/debuggingdelight/ethernity-cloud-sdk-registry/minio/minio"
             ":RELEASE.2023-03-13T19-46-17Z")
# Every docker model a test of this module made (Docker.__init__).
MODELS = []
# The label docker-compose gives each container of a project, naming it.
PROJECT_LABEL = "com.docker.compose.project"
# The label docker-compose gives each container of a project, naming the
# folder it ran the compose file from.
WORKING_DIR_LABEL = "com.docker.compose.project.working_dir"


def image(label):
    """The image ID of the model's image `label`."""
    return "sha256:" + hashlib.sha256(label.encode()).hexdigest()


def object_id(label):
    """A container's or a network's ID as docker prints it: 12 hex digits."""
    return hashlib.sha256(label.encode()).hexdigest()[:12]


def tree_images(tree, *references):
    """{reference: ID} the registry of `tree` serves: an image of its own for
    each of `references`, the las, securelock and trustedzone by default."""
    return {reference: image(f"{tree} {reference}") for reference in references or (LAS, SECURELOCK, TRUSTEDZONE)}


def compose_file_services(path):
    """[(service, image, container_name)] of the compose file `path` the
    agent writes (compose_form.compose_file_text): services indented two
    spaces, their keys four."""
    services, section, current = [], None, None
    for line in Path(path).read_text().splitlines():
        key = re.match(r'^(\s*)([A-Za-z0-9_.-]+):\s*(.*?)\s*$', line)
        if key is None:
            continue
        indent, name, value = len(key.group(1)), key.group(2), key.group(3)
        if indent == 0:
            section = name
        elif section == "services" and indent == 2:
            current = {"service": name, "image": None, "container_name": None}
            services.append(current)
        elif section == "services" and indent == 4 and name in ("image", "container_name"):
            current[name] = value.strip("\"'")
    return services


def split_options(args, valued=(), interspersed=True):
    """({option: [values]}, operands) of the arguments `args` of a docker
    command: an argument that begins with `-` before `--` is an option, the
    next argument its value for an option of `valued` written without `=`;
    every argument after `--` is an operand. Without `interspersed`
    (docker run) the options end at the first operand."""
    options, operands, i, ended = {}, [], 0, False
    while i < len(args):
        arg = args[i]
        if not ended and arg == "--":
            ended = True
        elif not ended and arg.startswith("-") and (interspersed or not operands):
            option, equals, value = arg.partition("=")
            if option in valued and not equals:
                i += 1
                value = args[i]
            options.setdefault(option, []).append(value)
        else:
            operands.append(arg)
        i += 1
    return options, operands


def unknown_option(options, known=()):
    """The (exit code, output) docker answers for an option of `options` that
    is not in `known`: exit 125 and `unknown flag`; None when there is
    none."""
    unknown = [option for option in options if option not in known]
    return (125, f"unknown flag: {unknown[0]}\nSee 'docker --help'.\n") if unknown else None


class Docker:
    """A model of the docker daemon and of docker-compose as the agent drives
    them. It does what docker 29.9.2, docker-compose v5.6.1 and registry:2
    do.

    Images. `names` maps each image name to the ID of the image it points at;
    `held` is the set of image IDs docker holds. An argument of DOCKER_ID's
    form is looked up as an ID alone; a digest reference
    <name>@sha256:<hex> finds the image whose ID is sha256:<hex> only where
    a name of the repository <name> points at it. `docker pull` points the
    name at the image the registry serves for it, or exits 1: a reference
    under localhost:5000 is served by the registry container, any other by
    `hub` ({reference: ID}). `docker tag` refuses a target of DOCKER_ID's
    form and one with a digest. `docker image inspect` exits 1 when one of
    its arguments finds no image. `docker rmi <name>` removes the name and
    deletes the image when no other name and no container holds it;
    `docker rmi <ID>` deletes an image that has one name or none and
    refuses, exit 1, one that two or more names hold or a container uses.
    An argument that begins with `-` before `--` is an option, refused with
    exit 125 when unknown.

    Containers. `containers` ({name: SimpleNamespace(id, image, project,
    service, tree, read_only, restart, running, working_dir)}), IDs of 12
    hex digits. `docker run -d ... --name registry -v
    <base>/<tree>:/var/lib/registry:ro <image>` creates the registry
    container; `registry_runs` gets each. `docker rm -f [-v] <names or IDs>`
    removes containers but those named in `unremovable`, exit 1 where one
    is left or not found; `docker ps -aq --filter label=...` and `--filter
    name=<pattern>...` (the values of `name` joined by OR, a pattern matched
    against the name with and without a leading '/') list IDs, followed by
    `ps_noise` where set; `docker network ls -q --filter label=...` and
    `docker network rm` act on `networks`. `docker ps -a` and `docker network
    ls` with `--filter label=<key>` and a `--format` of {{.ID}} and {{.Label
    "<key>"}} fields print a line for each container or network that
    carries the label <key> (a container PROJECT_LABEL, where it has a
    project, and WORKING_DIR_LABEL, where it has a working_dir; a network
    PROJECT_LABEL), a label it does not carry printed empty; such a listing
    of `failing_listings` ("ps", "network") exits 1.

    docker-compose. `docker-compose -p <project> -f <file> up -d --pull never
    --no-build [<service>...]` reads the agent's file (compose_file_services),
    exits 1 for a file of `unreadable`, where `failing_up` is set, and, with
    `--pull never`, "No such image" for a service whose image docker does not
    hold, with no pull; `up` makes the network
    <project>_default, which carries the label. `up_ended` makes `up`
    answer as a command ended at its time limit (exit code None). `ups` gets,
    for each `up`, (file, {image name: ID} of the services it started,
    whether a registry container existed). The object store's compose `up`
    starts the container etny-swift-stream in the project `docker`.

    The registry's answer (the agent's registry_answers, on_docker): each
    ask is appended to `asked` as (the count of `commands` then, host, port,
    seconds); it answers True where the registry container runs and
    `registry_silent` is not set.

    Every command is appended to `commands`, and to `issued`, which no test
    empties, with its time limit to `limits`. The references in
    `failing_pulls` and the names in `failing_tags` make their pull and their
    tag exit 1, a pull's error naming its count of pulls of the reference
    ("(pull <n>)"); a reference in `failing_once` makes its first pull exit
    1 alone, one in `ended_pulls` its pull answer as a command ended at its
    time limit (exit code None); `pull_times` gets (reference,
    time.monotonic()) of each pull. `inspect_answers` ({name: (exit code, stdout)}) replaces the
    answer of `docker image inspect --format {{.Id}} -- <name>`; where
    `unanswered` is set a `docker image inspect` without a format answers as a command
    ended at its time limit; the next `away` of those and of `docker version`
    exit 1, as while the daemon does not run; `at_start`
    ({service: function(docker)}) runs as a service's container starts;
    `docker info` answers `data_dir`, exit 1 for None; `during_pull` (function(docker, reference)) runs as each `docker pull`
    begins."""

    def __init__(self, registries, hub=None):
        self.registries = registries
        self.hub = {"registry@" + STOCK_REGISTRY: STOCK_REGISTRY, **(hub or {})}
        self.names = {}
        self.held = set()
        self.containers = {}
        self.networks = {}
        self.unreadable = set()
        self.commands = []
        self.issued = []
        self.limits = []
        self.ups = []
        self.registry_runs = []
        self.asked = []
        self.registry_silent = False
        self.failing_pulls = set()
        self.failing_once = set()
        self.ended_pulls = set()
        self.pull_times = []
        self.failing_tags = set()
        self.failing_registry = False
        self.failing_up = False
        self.up_ended = False
        self.ps_noise = ""
        self.unremovable = set()
        self.failing_listings = set()
        self.inspect_answers = {}
        self.unanswered = False
        self.away = 0
        self.at_start = {}
        self.data_dir = None
        self.during_pull = None
        # The node holds the stock registry as registry:2 and the object
        # store's image under its earlier tag.
        self.holds("registry:2", STOCK_REGISTRY)
        self.holds(STORE_TAG, STORE_ID)
        MODELS.append(self)

    def holds(self, name, image_id):
        """Puts the image `image_id` in docker under the name `name`."""
        self.names[name] = image_id
        self.held.add(image_id)

    def forget(self, image_id):
        """Deletes the image `image_id` and every name pointing at it."""
        self.held.discard(image_id)
        self.names = {name: found for name, found in self.names.items() if found != image_id}

    @staticmethod
    def repository(name):
        """The repository of the image name `name`: what precedes its @, or
        the colon of its tag."""
        if "@" in name:
            return name.split("@", 1)[0]
        return name.rsplit(":", 1)[0] if ":" in name.rsplit("/", 1)[-1] else name

    def resolve(self, ref):
        """The ID of the image `ref` finds, None when it finds none."""
        if DOCKER_ID.fullmatch(ref):
            return ref if ref in self.held else None
        if "@" in ref:
            repository, digest = ref.split("@", 1)
            named = any(found == digest and self.repository(name) == repository for name, found in self.names.items())
            return digest if digest in self.held and named else None
        return self.names.get(ref)

    def in_use(self, image_id):
        """Whether a container runs the image `image_id`."""
        return any(container.image == image_id for container in self.containers.values())

    def registry(self):
        """The registry container, None when there is none."""
        return self.containers.get("registry")

    def served(self):
        """{reference: ID} the registry on localhost:5000 serves."""
        registry = self.registry()
        if registry is None or not registry.running or registry.image != STOCK_REGISTRY:
            return {}
        return self.registries.get(registry.tree, {})

    def answers(self, host, port, seconds):
        """The agent's registry_answers on this model."""
        self.asked.append((len(self.commands), host, port, seconds))
        registry = self.registry()
        return registry is not None and registry.running and not self.registry_silent

    def pull(self, reference):
        if self.during_pull is not None:
            self.during_pull(self, reference)
        self.pull_times.append((reference, time.monotonic()))
        count = sum(1 for pulled, _ in self.pull_times if pulled == reference)
        if reference in self.ended_pulls:
            return None, ""
        if reference in self.failing_pulls or (reference in self.failing_once and count == 1):
            return 1, f"Error response from daemon: manifest for {reference} not found (pull {count})"
        served = self.served() if reference.startswith(REGISTRY) else self.hub
        if reference not in served:
            return 1, f"Error response from daemon: manifest for {reference} not found"
        self.holds(reference, served[reference])
        return 0, f"Status: Downloaded newer image for {reference}\n"

    def create(self, name, image_id, **properties):
        """Creates the container `name` running the image `image_id`."""
        fields = {"project": None, "service": None, "tree": None, "read_only": False, "restart": None,
                  "running": True, "working_dir": None, **properties}
        self.containers[name] = SimpleNamespace(id=object_id(f"{name} {len(self.issued)}"), image=image_id, **fields)

    def remove_image(self, ref):
        """Exit code of `docker rmi <ref>` for one argument."""
        if DOCKER_ID.fullmatch(ref):
            names = [name for name, found in self.names.items() if found == ref]
            if ref not in self.held or len(names) > 1 or self.in_use(ref):
                return 1
            for name in names:
                del self.names[name]
            self.held.discard(ref)
            return 0
        found = self.names.pop(ref, None)
        if found is None:
            return 1
        if found not in self.names.values() and not self.in_use(found):
            self.held.discard(found)
        return 0

    def run(self, args, timeout):
        """(exit code, stdout) of the command `args` given `timeout`."""
        args = list(args)
        self.commands.append(args)
        self.issued.append(args)
        self.limits.append((args, timeout))
        if args[0] == "docker-compose":
            return self.compose(args)
        if args[:2] == ["docker", "pull"]:
            options, operands = split_options(args[2:])
            return unknown_option(options) or self.pull(operands[0])
        if args[:2] == ["docker", "tag"]:
            options, operands = split_options(args[2:])
            if unknown_option(options):
                return unknown_option(options)
            source, target = operands
            found = self.resolve(source)
            if found is None or target in self.failing_tags or DOCKER_ID.fullmatch(target) or "@" in target:
                return 1, f"Error response from daemon: No such image: {source}"
            self.names[target] = found
            return 0, ""
        if args == DOCKER_VERSION:
            if self.away:
                self.away -= 1
                return 1, "\n"
            return 0, "29.9.2\n"
        if args == ["docker", "info", "--format", "{{.DockerRootDir}}"]:
            return (1, "") if self.data_dir is None else (0, f"{self.data_dir}\n")
        if args[:3] == ["docker", "image", "inspect"]:
            options, refs = split_options(args[3:], valued=("--format",))
            if unknown_option(options, ("--format",)):
                return unknown_option(options, ("--format",))
            if options.get("--format") == ["{{len .RepoTags}} {{len .RepoDigests}}"]:
                found = self.resolve(refs[0])
                names = [name for name, named in self.names.items() if named == found]
                return (1, "") if found is None else (0, f"{sum('@' not in name for name in names)} "
                                                         f"{sum('@' in name for name in names)}\n")
            formatted = options.get("--format") == ["{{.Id}}"]
            if self.unanswered and not formatted:
                return None, ""
            if self.away and not formatted:
                self.away -= 1
                return 1, "[]\n"
            if formatted and len(refs) == 1 and refs[0] in self.inspect_answers:
                return self.inspect_answers[refs[0]]
            found = [self.resolve(ref) for ref in refs]
            printed = "".join(f"{found_id}\n" for found_id in found if found_id is not None) if formatted else "[]\n"
            return (1 if not refs or None in found else 0), printed
        if args[:2] == ["docker", "rmi"]:
            options, refs = split_options(args[2:])
            if unknown_option(options):
                return unknown_option(options)
            codes = [self.remove_image(ref) for ref in refs]
            return max(codes, default=1), ""
        if args[:2] == ["docker", "images"]:
            return 0, "".join(f"{name}\n" for name in self.names)
        if args[:3] == ["docker", "rm", "-f"]:
            missing = 0
            for ref in [arg for arg in args[3:] if not arg.startswith("-")]:
                found = [name for name, container in self.containers.items() if ref in (name, container.id)]
                for name in found:
                    if name not in self.unremovable:
                        del self.containers[name]
                missing += not found or any(name in self.unremovable for name in found)
            return (1 if missing else 0), ""
        if args[:3] == ["docker", "ps", "-a"] or args[:4] == ["docker", "network", "ls", "--filter"]:
            return self.formatted_listing(args)
        if args[:3] == ["docker", "ps", "-aq"]:
            filters = [args[i + 1] for i, arg in enumerate(args) if arg == "--filter"]
            labels = [value.split("=", 1)[1] for value in filters if value.startswith("label=")]
            patterns = [re.compile(value.split("=", 1)[1]) for value in filters if value.startswith("name=")]
            if set(filters) - {value for value in filters if value.startswith(("label=", "name="))}:
                raise AssertionError(f"the model of docker lists by no such filter {args}")
            found = [container.id for name, container in self.containers.items()
                     if all(label == f"{PROJECT_LABEL}={container.project}" for label in labels)
                     and (not patterns or any(p.search(name) or p.search(f"/{name}") for p in patterns))]
            return 0, "".join(f"{found_id}\n" for found_id in found) + self.ps_noise
        if args[:5] == ["docker", "network", "ls", "-q", "--filter"]:
            label = args[5].split("=", 1)[1]
            return 0, "".join(f"{network.id}\n" for network in self.networks.values()
                              if label == f"{PROJECT_LABEL}={network.project}")
        if args[:3] == ["docker", "network", "rm"]:
            removed = [name for name, network in self.networks.items() if network.id in args[3:]]
            for name in removed:
                del self.networks[name]
            return (0 if len(removed) == len(args[3:]) else 1), ""
        if args[:2] == ["docker", "run"]:
            return self.run_registry(args[2:])
        raise AssertionError(f"the model of docker has no command {args}")

    def formatted_listing(self, args):
        """(exit code, stdout) of `docker ps -a` or `docker network ls` with
        one `--filter label=<key>` and a `--format`."""
        kind = args[1]
        options, operands = split_options(args[2:] if kind == "ps" else args[3:], valued=("--filter", "--format"))
        known = ("-a", "--filter", "--format") if kind == "ps" else ("--filter", "--format")
        if unknown_option(options, known) or operands:
            raise AssertionError(f"the model of docker has no listing {args}")
        if kind in self.failing_listings:
            return 1, ""
        (key,) = [value.split("=", 1)[1] for value in options["--filter"]]
        (template,) = options["--format"]
        listed = self.containers.values() if kind == "ps" else self.networks.values()
        lines = []
        for item in listed:
            labels = {PROJECT_LABEL: item.project, WORKING_DIR_LABEL: getattr(item, "working_dir", None)}
            labels = {name: value for name, value in labels.items() if value is not None}
            if key not in labels:
                continue
            line = re.sub(r'\{\{\.ID\}\}|\{\{\.Label "([^"]+)"\}\}',
                          lambda field: item.id if field.group(1) is None else labels.get(field.group(1), ""), template)
            if "{{" in line:
                raise AssertionError(f"the model of docker prints no such field {template}")
            lines.append(f"{line}\n")
        return 0, "".join(lines)

    def run_registry(self, args):
        options, operands = split_options(args, valued=("-p", "--name", "-v"), interspersed=False)
        if options.get("--name") != ["registry"] or set(options) - {"-d", "-p", "--name", "-v", "--restart"}:
            raise AssertionError(f"the model of docker runs no container {args}")
        if "registry" in self.containers:
            return 125, 'docker: Error response from daemon: Conflict. The container name "/registry" is already in use'
        image_id = self.resolve(operands[0])
        if image_id is None:
            if operands[0] not in self.hub:
                return 125, f"Unable to find image '{operands[0]}' locally"
            image_id = self.hub[operands[0]]
            self.held.add(image_id)
        volume = options["-v"][0]
        read_only = volume.endswith(":ro")
        source = volume[:-len(":ro")] if read_only else volume
        self.create("registry", image_id, tree=source.rsplit(":/var/lib/registry", 1)[0].replace("\\", "/")
                    .rsplit("/", 1)[-1], read_only=read_only, restart=(options.get("--restart") or [None])[0],
                    running=not self.failing_registry, others=sorted(self.containers))
        self.registry_runs.append(self.registry())
        if self.failing_registry:
            return 125, "docker: Error response from daemon: driver failed programming external connectivity"
        return 0, "registry\n"

    def compose(self, args):
        options, operands = split_options(args[1:], valued=("-p", "-f", "--pull"))
        path, command, named = options["-f"][0], operands[0], operands[1:]
        if path.endswith("docker-compose-swift-stream.yml"):
            self.create("etny-swift-stream", STORE_ID, project="docker", service="swift-stream")
            return 0, ""
        if command != "up":
            raise AssertionError(f"the model of docker-compose has no command {args}")
        assert options.get("--pull") == ["never"] and "--no-build" in options and "-d" in options, args
        if path in self.unreadable:
            return 1, "yaml: line 1: did not find expected key"
        if self.up_ended:
            return None, ""
        if self.failing_up:
            return 1, "Error response from daemon: the enclave failed to start"
        project = options["-p"][0]
        self.networks.setdefault(f"{project}_default", SimpleNamespace(id=object_id(f"{project} network"),
                                                                       project=project))
        started, registry_present = {}, self.registry() is not None
        for service in compose_file_services(path):
            if named and service["service"] not in named:
                continue
            image_id = self.names.get(service["image"])
            if image_id is None:
                return 1, f"Error response from daemon: No such image: {service['image']}"
            self.create(service["container_name"], image_id, project=project, service=service["service"])
            started[service["image"]] = image_id
            if service["service"] in self.at_start:
                self.at_start[service["service"]](self)
        self.ups.append((path, started, registry_present))
        return 0, ""


@pytest.fixture(scope="module")
def agent():
    """etny-node.py as a module, loaded from its path (its name is no
    identifier); its entry point runs under __main__ alone."""
    spec = importlib.util.spec_from_file_location("etny_node", NODE / "etny-node.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(autouse=True)
def no_prune_and_no_removal_of_the_agents_own_images(agent):
    """Over every test of the module, on every docker model it made: no
    command is a prune, no `docker rmi` argument is the registry image's ID,
    its own name (REGISTRY_HOLDER), REGISTRY_IMAGE, the object store's image
    (OBJECT_STORE_IMAGE) or the ID it names, every removal of a container is
    `docker rm -f -v`, so its anonymous volumes go with it, and every
    command had a time limit above 0."""
    MODELS.clear()
    yield
    own = {STOCK_REGISTRY, agent.REGISTRY_HOLDER, agent.REGISTRY_IMAGE, agent.OBJECT_STORE_IMAGE, STORE_ID}
    for docker in MODELS:
        for command in docker.issued:
            assert not any("prune" in arg for arg in command), command
            if command[:2] == ["docker", "rmi"]:
                assert not set(split_options(command[2:])[1]) & own, command
            if command[:2] == ["docker", "rm"]:
                assert command[2:4] == ["-f", "-v"], command
        assert all(timeout is not None and timeout > 0 for _, timeout in docker.limits)


def on_docker(agent, monkeypatch, docker):
    """The agent's commands act on `docker` through its runners
    (run_subprocess_status, run_subprocess_bounded), its wait for the
    registry's answer asks `docker` (Docker.answers), and the object store's
    compose up is recorded."""
    monkeypatch.setattr(agent, "registry_answers", docker.answers)
    monkeypatch.setattr(agent, "run_subprocess_status", lambda args, timeout, logger, env=None: docker.run(args, timeout))
    monkeypatch.setattr(agent, "run_subprocess_bounded", lambda args, timeout: docker.run(args, timeout))
    monkeypatch.setattr(agent, "object_store_up", lambda logger, timeout: docker.run(
        ["docker-compose", "-f", "docker-compose-swift-stream.yml", "up", "-d", "swift-stream"], timeout))


def node_on(agent, monkeypatch, tmp_path, docker, keep=5, start=True, base=None):
    """An EtnyPoXNode working in its base path `base`, `tmp_path` by
    default, whose commands act on `docker` through the agent's runners
    (on_docker), keeping the images of `keep` trees, its registry image ID
    file under tmp_path. The agent keeps no registry image ID yet; with
    `start` the agent's start check (held_registry_image) has found docker
    holding the stock registry, and its commands are left out of
    docker.commands. A failed pull is run again 0.05 s after it
    (ENCLAVE_PULL_RETRY_SECONDS), and its starts make no users of the object
    store."""
    base = base or tmp_path
    base.mkdir(parents=True, exist_ok=True)
    on_docker(agent, monkeypatch, docker)
    AdminStore(monkeypatch)
    monkeypatch.setattr(agent, "ENCLAVE_PULL_RETRY_SECONDS", 0.05)
    monkeypatch.setattr(agent, "registry_image", {"id": None, "held": None, "pull_after": 0.0, "said": ""})
    monkeypatch.setattr(agent, "REGISTRY_ID_FILE", str(tmp_path / "registry-image.id"))
    if start:
        assert agent.held_registry_image() == STOCK_REGISTRY
        del docker.commands[:]
    monkeypatch.setattr(agent, "await_enclave_runtime", lambda name, timeout: (True, 0.0))
    monkeypatch.setattr(agent.config, "enclave_start_stagger_seconds", 90.0)
    monkeypatch.setattr(agent.config, "enclave_image_trees_kept", keep)
    monkeypatch.setattr(agent, "integration_test_passed", {})
    monkeypatch.setattr(agent, "integration_test_remeasure", set())
    monkeypatch.setattr(agent, "integration_test_retry", {})
    monkeypatch.setattr(agent, "TESTED_LAS_AGAIN_SECONDS", 0.05)
    monkeypatch.setattr(agent, "_tested_las_unanswered", {})
    monkeypatch.setattr(agent.placement, "_images", {})
    monkeypatch.chdir(base)
    node = object.__new__(agent.EtnyPoXNode)
    node.logger = logging.getLogger("test")
    node._EtnyPoXNode__network = "bloxberg_testnet"
    node.cache_config = SimpleNamespace(base_path=base,
                                        tested_las_filepath=lambda name: base / f"las-tested-{name}.yml",
                                        tested_las_id_filepath=lambda name: base / f"las-tested-{name}.id")
    node.storage = SimpleNamespace(download_many=lambda hashes, kind, attempts, delay, **bounds: fetch(docker, base,
                                                                                                        hashes))
    node._EtnyPoXNode__number_of_cpus = 8
    node._EtnyPoXNode__pox_is_20 = True
    node._EtnyPoXNode__enclave_up = False
    node._EtnyPoXNode__tested_las_answer = (None, None)
    node._EtnyPoXNode__tested_las_ask_at = 0.0
    node._EtnyPoXNode__trustedzones = {NAME: "dcap", OTHER_NAME: "dcap"}
    node._EtnyPoXNode__integration_images = [NAME, OTHER_NAME]
    docker.files = {}
    return without_users(node)


def fetch(docker, base, cids):
    """Storage.download_many as the agent calls it, on `base`: a CID whose
    path exists is reused; a compose of `docker.files` is written as a file,
    any other CID extracted as a directory with the registry layout
    (utils.IMAGE_TREE_REGISTRY). Each is appended to docker.commands,
    ["reuse", cid] or ["fetch", cid]. True."""
    for cid in cids:
        path = base / cid
        if path.exists() and cid not in docker.files:
            docker.commands.append(["reuse", cid])
        elif cid in docker.files:
            path.write_text(docker.files[cid])
            docker.commands.append(["fetch", cid])
        else:
            (path / utils.IMAGE_TREE_REGISTRY).mkdir(parents=True)
            docker.commands.append(["fetch", cid])
    return True


def compose(*services):
    """A compose of the form with the services `services`, the las,
    securelock and trustedzone by default."""
    lines = ["services:"]
    for service in services or ("las", "etny-securelock", "etny-trustedzone"):
        lines += [f"  {service}:", f"    container_name: {service}",
                  f"    image: {compose_form.SERVICE_IMAGES[service]}"]
    return "\n".join(lines + ["networks:", "  ethernity:", "    external: true"]) + "\n"


def deadline_from_now(seconds=None):
    return time.monotonic() + (seconds if seconds is not None else 900)


def run_order(node, tmp_path, order_id, tree, text, trustedzones=None, deadline=None):
    """Runs order `order_id` of the image tree `tree` with the compose `text`
    (which the form takes), the order's trustedzone names `trustedzones`,
    None for an environment that runs its tree's own LAS, as an integration
    test and a memory probe start one, by `deadline` (900 s from now by default), and removes its containers.
    The agent writes its own compose from the form's values."""
    values, refusal = compose_form.compose_values(text.encode())
    assert refusal is None, refusal
    node._EtnyPoXNode__write_order_compose(order_id, values, ORDER_STORE)
    node._EtnyPoXNode__start_enclave_environment(tree, values, deadline or deadline_from_now(), trustedzones)
    node._EtnyPoXNode__enclave_environment_down()


def order_of(path):
    """The order id of the compose file `path` the agent writes."""
    return Path(path).parent.name


def ran(docker, order_id):
    """{image name: ID} the services of order `order_id`'s compose ran, over
    its `docker-compose up` runs."""
    started = {}
    for compose_path, ids, _ in docker.ups:
        if order_of(compose_path) == str(order_id):
            started.update(ids)
    return started


def commands_of(docker, start):
    return docker.commands[start:]


def pulls(commands):
    """The references of the `docker pull` commands among `commands`."""
    return [command[-1] for command in commands if command[:2] == ["docker", "pull"]]


def registry_runs(commands):
    """The `docker run` commands and the removals naming the registry."""
    return [command for command in commands
            if command[:2] == ["docker", "run"] or (command[:3] == ["docker", "rm", "-f"] and "registry" in command)]


def tags_of(commands, targets):
    """The `docker tag` commands among `commands` whose target is one of
    `targets`."""
    return [command for command in commands if command[:2] == ["docker", "tag"] and command[-1] in targets]


def pass_integration_test(node, tmp_path, name, tree, text=None):
    """Runs trustedzone `name`'s integration test on the image tree `tree`,
    whose registered compose is `text`, by default one with the las,
    securelock and trustedzone; its enclave writes the result and the
    capability objects."""
    docker_files = next(model for model in MODELS if hasattr(model, "files")).files
    docker_files[TREE_COMPOSE] = text if text is not None else compose()

    def prerequisites(bucket_name, order_id, values, deadline):
        node._EtnyPoXNode__write_order_compose(order_id, values, TEST_STORE)

    node.build_prerequisites_integration_test = prerequisites
    node.wait_for_enclave_v2 = lambda bucket_name, object_name, timeout: True
    node.swift_stream_service = SimpleNamespace(read_object=lambda bucket_name, object_name, max_bytes, path=None: (
                                                    True, b"written"),
                                                delete_bucket=lambda bucket_name: None,
                                                within=lambda deadline: contextlib.nullcontext())
    node._EtnyPoXNode__latest_trustedzone_image = lambda image: (tree, TREE_COMPOSE)
    assert node._EtnyPoXNode__run_integration_test(name) == (tree, "written", "written")


def las_files(tmp_path, name=NAME):
    """The tested LAS's LAS file and ID file of trustedzone `name`."""
    return tmp_path / f"las-tested-{name}.yml", tmp_path / f"las-tested-{name}.id"


def kept_las(tree, las_id):
    """The text of a tested LAS's ID file that names the tree `tree` and the
    ID `las_id`."""
    return json.dumps({"tree": tree, "id": las_id})


def inspected_names(docker):
    """The arguments of every `docker image inspect` that are no image ID."""
    return [arg for command in docker.commands if command[:3] == ["docker", "image", "inspect"]
            for arg in command[3:] if arg not in ("--format", "{{.Id}}", "--") and not DOCKER_ID.fullmatch(arg)]


def removals(docker):
    """The arguments of every `docker rmi` the agent issued."""
    return [arg for command in docker.issued if command[:2] == ["docker", "rmi"]
            for arg in split_options(command[2:])[1]]


def test_a_second_order_of_a_tree_pulls_nothing_and_tags_each_name_from_its_id(agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    run_order(node, tmp_path, 1, TREE_A, compose())
    assert utils.enclave_image_record(str(tmp_path)) == [(TREE_A, tree_images(TREE_A))]
    docker.names.update({reference: image("another tree's") for reference in (LAS, SECURELOCK, TRUSTEDZONE)})
    docker.held.add(image("another tree's"))
    start = len(docker.commands)
    run_order(node, tmp_path, 2, TREE_A, compose())
    commands = commands_of(docker, start)
    assert pulls(commands) == [] and [command[:2] for command in registry_runs(commands)] == [["docker", "rm"]]
    assert ["docker", "image", "inspect", *tree_images(TREE_A).values()] in commands
    assert tags_of(commands, (LAS, SECURELOCK, TRUSTEDZONE)) == [
        ["docker", "tag", "--", tree_images(TREE_A)[reference], reference]
        for reference in (LAS, SECURELOCK, TRUSTEDZONE)]
    assert ran(docker, 2) == tree_images(TREE_A)


@pytest.mark.parametrize("marker", [f'["{TREE_A}"]', f"{TREE_A}\n"], ids=["hash list", "bare hash"])
def test_a_tree_in_the_record_of_an_earlier_agent_is_pulled_and_recorded_with_its_ids(
        agent, monkeypatch, tmp_path, marker):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    for reference in (LAS, SECURELOCK, TRUSTEDZONE):
        docker.holds(utils.tree_image_tag(reference, TREE_A), image("earlier"))
        docker.holds(reference, image("earlier"))
    (tmp_path / utils.ENCLAVE_IMAGES_MARKER).write_text(marker)
    node = node_on(agent, monkeypatch, tmp_path, docker)
    run_order(node, tmp_path, 1, TREE_A, compose())
    assert pulls(docker.commands) == [LAS, SECURELOCK, TRUSTEDZONE]
    assert len(registry_runs(docker.commands)) == 3
    assert ran(docker, 1) == tree_images(TREE_A)
    assert utils.enclave_image_record(str(tmp_path)) == [(TREE_A, tree_images(TREE_A))]


def test_a_recorded_id_docker_no_longer_holds_makes_the_order_pull(agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    run_order(node, tmp_path, 1, TREE_A, compose())
    docker.forget(tree_images(TREE_A)[SECURELOCK])
    docker.holds(SECURELOCK, image("another tree's"))
    start = len(docker.commands)
    run_order(node, tmp_path, 2, TREE_A, compose())
    commands = commands_of(docker, start)
    assert ["docker", "image", "inspect", *tree_images(TREE_A).values()] in commands
    assert tags_of(commands, (LAS, SECURELOCK, TRUSTEDZONE)) == []
    assert pulls(commands) == [LAS, SECURELOCK, TRUSTEDZONE]
    assert ran(docker, 2) == tree_images(TREE_A)


def test_a_tag_from_an_id_that_fails_makes_the_order_pull(agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    run_order(node, tmp_path, 1, TREE_A, compose())
    docker.holds(SECURELOCK, image("another tree's"))
    docker.failing_tags = {SECURELOCK}
    start = len(docker.commands)
    run_order(node, tmp_path, 2, TREE_A, compose())
    commands = commands_of(docker, start)
    assert ["docker", "tag", "--", tree_images(TREE_A)[SECURELOCK], SECURELOCK] in commands
    assert pulls(commands) == [LAS, SECURELOCK, TRUSTEDZONE] and len(registry_runs(commands)) == 3
    assert ran(docker, 2) == tree_images(TREE_A)


def test_a_pull_that_fails_part_way_records_and_names_what_was_pulled_before_it(agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A), TREE_B: tree_images(TREE_B)})
    docker.failing_pulls = {TRUSTEDZONE}
    node = node_on(agent, monkeypatch, tmp_path, docker, keep=1)
    with pytest.raises(agent.EnclaveFailed, match="^the enclave images were not pulled"):
        run_order(node, tmp_path, 1, TREE_A, compose())
    assert pulls(docker.commands) == [LAS, SECURELOCK, TRUSTEDZONE, TRUSTEDZONE]
    assert docker.ups == [] and docker.registry() is None
    pulled = {reference: tree_images(TREE_A)[reference] for reference in (LAS, SECURELOCK)}
    assert utils.enclave_image_record(str(tmp_path)) == [(TREE_A, pulled)]
    assert all(docker.names[utils.tree_image_tag(reference, TREE_A)] == pulled[reference] for reference in pulled)
    # The tree leaves the record like any other: what it pulled goes.
    docker.failing_pulls = set()
    run_order(node, tmp_path, 2, TREE_B, compose())
    assert not set(pulled.values()) & docker.held
    assert not any(name.endswith(f":{TREE_A}") for name in docker.names)


def test_a_compose_that_fails_at_up_leaves_its_tree_in_the_record_with_its_ids(agent, monkeypatch, tmp_path):
    docker = Docker({tree: tree_images(tree) for tree in (TREE_A, TREE_B, TREE_C)})
    node = node_on(agent, monkeypatch, tmp_path, docker, keep=2)
    docker.failing_up = True
    with pytest.raises(agent.EnclaveFailed, match="^the enclave containers did not start"):
        run_order(node, tmp_path, 1, TREE_A, compose())
    assert utils.enclave_image_record(str(tmp_path)) == [(TREE_A, tree_images(TREE_A))]
    holders = [utils.tree_image_tag(reference, TREE_A) for reference in (LAS, SECURELOCK, TRUSTEDZONE)]
    assert all(docker.names.get(holder) == tree_images(TREE_A)[reference]
               for holder, reference in zip(holders, (LAS, SECURELOCK, TRUSTEDZONE)))
    docker.failing_up = False
    run_order(node, tmp_path, 2, TREE_B, compose())
    run_order(node, tmp_path, 3, TREE_C, compose())
    assert [tree for tree, _ in utils.enclave_image_record(str(tmp_path))] == [TREE_C, TREE_B]
    assert all(["docker", "rmi", "--", holder] in docker.commands for holder in holders)
    assert not any(name.endswith(f":{TREE_A}") for name in docker.names)


@pytest.mark.parametrize("answer", [
    (0, ""), (0, f"{image('one')}\n{image('two')}\n"), (0, image("x").upper().replace("SHA256", "sha256") + "\n"),
    (0, image("x")[:-1] + "\n"), (0, image("x")[len("sha256:"):] + "\n"), (1, image("x") + "\n"), (None, "")],
    ids=["empty", "two lines", "upper-case hex", "63 digits", "no sha256", "exit 1", "no answer"])
def test_an_inspect_answer_of_another_shape_gives_no_id_and_the_next_order_pulls(
        agent, monkeypatch, tmp_path, caplog, answer):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    docker.inspect_answers = {SECURELOCK: answer}
    node = node_on(agent, monkeypatch, tmp_path, docker)
    with caplog.at_level(logging.WARNING, logger="test"):
        run_order(node, tmp_path, 1, TREE_A, compose())
    assert [record.getMessage() for record in caplog.records if record.name == "test"] == [
        f"The image ID of {SECURELOCK} was not read after its pull; the next order of {TREE_A} pulls it again"]
    ids = tree_images(TREE_A)
    del ids[SECURELOCK]
    assert utils.enclave_image_record(str(tmp_path)) == [(TREE_A, ids)]
    assert utils.tree_image_tag(SECURELOCK, TREE_A) not in docker.names
    start = len(docker.commands)
    run_order(node, tmp_path, 2, TREE_A, compose())
    assert pulls(commands_of(docker, start)) == [LAS, SECURELOCK, TRUSTEDZONE]


def test_every_reference_is_pulled_with_docker_pull_after_the_options_end_and_its_id_read_straight_after(
        agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    run_order(node, tmp_path, 1, TREE_A, compose())
    commands = docker.commands
    assert pulls(commands) == [LAS, SECURELOCK, TRUSTEDZONE]
    reads = [i for i, command in enumerate(commands)
             if command[:6] == ["docker", "image", "inspect", "--format", "{{.Id}}", "--"]
             and command[6] in (LAS, SECURELOCK, TRUSTEDZONE)]
    assert [commands[i][6] for i in reads][:3] == [LAS, SECURELOCK, TRUSTEDZONE]
    assert all(commands[i - 1] == ["docker", "pull", "--", commands[i][6]] for i in reads[:3])
    assert dict(utils.enclave_image_record(str(tmp_path)))[TREE_A] == tree_images(TREE_A)


def test_every_compose_run_of_an_order_names_the_agents_project_and_neither_pulls_nor_builds(
        agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    docker.create("left-by-an-order", image("left"), project=agent.ENCLAVE_COMPOSE_PROJECT, service="left")
    docker.create("etny-swift-stream", STORE_ID, project="docker", service="swift-stream")
    at_up = []
    docker.at_start["las"] = lambda docker: at_up.append(set(docker.containers))
    start = len(docker.commands)
    run_order(node, tmp_path, 1, TREE_A, compose())
    commands = commands_of(docker, start)
    runs = [i for i, command in enumerate(commands) if command[:1] == ["docker-compose"]]
    compose_path = node.order_docker_compose_file
    assert [commands[i][1:5] for i in runs] == [["-p", agent.ENCLAVE_COMPOSE_PROJECT, "-f", compose_path]] * 2
    assert [commands[i][5:] for i in runs] == [["up", "-d", "--pull", "never", "--no-build", "las",
                                                "etny-trustedzone"],
                                               ["up", "-d", "--pull", "never", "--no-build", "etny-securelock"]]
    assert "left-by-an-order" not in at_up[0]
    assert "left-by-an-order" not in docker.containers and "etny-swift-stream" in docker.containers
    assert not any(container.project == agent.ENCLAVE_COMPOSE_PROJECT for container in docker.containers.values())
    assert docker.networks == {}
    assert ran(docker, 1) == tree_images(TREE_A)


def test_the_agents_start_removes_the_containers_of_its_project_whatever_their_names(agent, monkeypatch):
    docker = Docker({})
    on_docker(agent, monkeypatch, docker)
    monkeypatch.setattr(agent, "_enclave_cleanup_done", False)
    docker.create("named-by-a-compose", image("one"), project=agent.ENCLAVE_COMPOSE_PROJECT, service="one")
    docker.create(f"{agent.ENCLAVE_COMPOSE_PROJECT}-two-1", image("two"), project=agent.ENCLAVE_COMPOSE_PROJECT,
                  service="two")
    docker.create("etny-swift-stream", image("object store"), project="docker", service="swift-stream")
    docker.create("not-of-a-compose", image("three"))
    agent.terminate_stale_enclave_containers()
    assert ["docker", "ps", "-aq", "--filter", f"label={PROJECT_LABEL}={agent.ENCLAVE_COMPOSE_PROJECT}"] in \
        docker.commands
    assert sorted(docker.containers) == ["etny-swift-stream", "not-of-a-compose"]
    assert [limit for command, limit in docker.limits if command[:3] == ["docker", "rm", "-f"]] == [
        agent.DOCKER_CHANGE_SECONDS] * 2
    # The removal's listing by label, then the read-back: the fixed names,
    # the label.
    assert [limit for command, limit in docker.limits if command[:3] == ["docker", "ps", "-aq"]] == [
        agent.DOCKER_INSPECT_SECONDS] * 3


def test_the_agents_start_removes_by_its_fixed_names_and_its_label(agent, monkeypatch, caplog):
    """The start lists by no ancestor, and its read-back of the fixed names
    and the label answers that none stands."""
    docker = Docker({})
    on_docker(agent, monkeypatch, docker)
    monkeypatch.setattr(agent, "_enclave_cleanup_done", False)
    held = image("an enclave image")
    docker.names["localhost:5000/etny-securelock:latest"] = held
    docker.create("another", held)
    docker.create(agent.ENCLAVE_SECURELOCK, held)
    with caplog.at_level(logging.INFO):
        agent.terminate_stale_enclave_containers()
    assert sorted(docker.containers) == ["another"]
    assert not [arg for command in docker.commands for arg in command if arg.startswith("ancestor=")]
    assert "no enclave container or network of an earlier run stands" in caplog.text


def start_removal(agent, monkeypatch, docker, orders_dirs, caplog):
    """The agent's start removal (terminate_stale_enclave_containers) over
    `docker` with the orders folders `orders_dirs`, logged at INFO."""
    on_docker(agent, monkeypatch, docker)
    monkeypatch.setattr(agent, "_enclave_cleanup_done", False)
    with caplog.at_level(logging.INFO):
        agent.terminate_stale_enclave_containers(orders_dirs)


def project_listings(agent, docker):
    """The time limits of the start's listings of the compose projects."""
    return [limit for command, limit in docker.limits
            if command[:3] == ["docker", "ps", "-a"] or command[:4] == ["docker", "network", "ls", "--filter"]]


def test_the_agents_start_removes_the_containers_and_networks_of_a_project_named_by_digits(
        agent, monkeypatch, tmp_path, caplog):
    """docker-compose names the project of a compose it runs from an order's
    folder with no project name by the folder: the order's id."""
    docker = Docker({})
    docker.create("1234_las_1", image("las"), project="1234", service="las")
    docker.create("web", image("web"), project="1234", service="web")
    docker.create("grafana", image("grafana"), project="monitoring", service="grafana",
                  working_dir="/opt/monitoring")
    docker.create("etny-swift-stream", image("object store"), project="docker", service="swift-stream")
    docker.networks["1234_default"] = SimpleNamespace(id=object_id("1234 network"), project="1234")
    docker.networks["monitoring_default"] = SimpleNamespace(id=object_id("monitoring network"), project="monitoring")
    start_removal(agent, monkeypatch, docker, [str(tmp_path / "node" / "bloxberg_testnet" / "orders")], caplog)
    assert sorted(docker.containers) == ["etny-swift-stream", "grafana"]
    assert sorted(docker.networks) == ["monitoring_default"]
    assert "no container or network of an order folder's compose project stands" in caplog.text
    # Its listing and its read-back, each of the containers and the networks.
    assert project_listings(agent, docker) == [agent.DOCKER_INSPECT_SECONDS] * 4


def test_the_agents_start_removes_a_project_whose_working_directory_is_under_an_orders_folder(
        agent, monkeypatch, tmp_path, caplog):
    orders = tmp_path / "node" / "bloxberg_testnet" / "orders"
    docker = Docker({})
    docker.create("dapp-web-1", image("web"), project="dapp", service="web", working_dir=str(orders / "77"))
    docker.create("beside-1", image("beside"), project="beside", service="beside",
                  working_dir=str(tmp_path / "node" / "bloxberg_testnet" / "orders-kept" / "77"))
    docker.create("other-network-1", image("other"), project="other", service="other",
                  working_dir=str(tmp_path / "node" / "polygon_mainnet" / "orders" / "77"))
    docker.networks["dapp_default"] = SimpleNamespace(id=object_id("dapp network"), project="dapp")
    docker.networks["beside_default"] = SimpleNamespace(id=object_id("beside network"), project="beside")
    start_removal(agent, monkeypatch, docker, [str(orders)], caplog)
    assert sorted(docker.containers) == ["beside-1", "other-network-1"]
    assert sorted(docker.networks) == ["beside_default"]


@pytest.mark.parametrize("failing, what", [("ps", "containers"), ("network", "networks")])
def test_a_listing_of_the_projects_that_does_not_answer_is_said_and_the_start_goes_on(
        agent, monkeypatch, tmp_path, caplog, failing, what):
    docker = Docker({})
    docker.create("1234_las_1", image("las"), project="1234", service="las")
    docker.failing_listings.add(failing)
    start_removal(agent, monkeypatch, docker, [str(tmp_path / "orders")], caplog)
    assert f"Startup cleanup: docker did not answer the listing of the {what} of compose projects" in caplog.text
    assert ("1234_las_1" in docker.containers) == (failing == "ps")


def test_a_container_of_an_orders_project_the_removal_leaves_is_named_by_its_id(agent, monkeypatch, tmp_path, caplog):
    docker = Docker({})
    docker.create("1234_las_1", image("las"), project="1234", service="las")
    docker.unremovable.add("1234_las_1")
    start_removal(agent, monkeypatch, docker, [str(tmp_path / "orders")], caplog)
    assert (f"Startup cleanup: docker still holds the containers or networks of orders' compose projects "
            f"{docker.containers['1234_las_1'].id}") in caplog.text


def test_the_removal_by_label_passes_on_only_words_of_an_ids_form(agent, monkeypatch):
    docker = Docker({})
    on_docker(agent, monkeypatch, docker)
    docker.create("of-the-project", image("one"), project=agent.ENCLAVE_COMPOSE_PROJECT, service="one")
    docker.ps_noise = "WARNING: Error loading config file: /root/.docker/config.json -q --all\n"
    assert agent.remove_enclave_environment(logging.getLogger("test")) is None
    (removal,) = [command for command in docker.commands if command[:3] == ["docker", "rm", "-f"]]
    assert removal[4:] == [object_id(f"of-the-project {0}")] or len(removal[4:]) == 1
    assert all(agent.DOCKER_OBJECT_ID.fullmatch(word) for word in removal[4:])
    assert docker.containers == {}


def test_a_container_an_earlier_order_left_with_the_projects_label_is_gone_before_the_registry_starts(
        agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    docker.create("left-by-an-earlier-order", image("left"), project=agent.ENCLAVE_COMPOSE_PROJECT)
    docker.networks["etny-enclave_default"] = SimpleNamespace(id=object_id("left network"),
                                                              project=agent.ENCLAVE_COMPOSE_PROJECT)
    run_order(node, tmp_path, 1, TREE_A, compose())
    (registry,) = docker.registry_runs
    assert "left-by-an-earlier-order" not in registry.others
    assert "left-by-an-earlier-order" not in docker.containers and docker.networks == {}


def test_an_orders_end_removes_a_container_of_its_project_that_carries_the_label_alone(agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    docker.at_start["las"] = lambda docker: docker.create("started-by-a-service", image("left"),
                                                          project=agent.ENCLAVE_COMPOSE_PROJECT)
    run_order(node, tmp_path, 1, TREE_A, compose())
    assert not any(container.project == agent.ENCLAVE_COMPOSE_PROJECT for container in docker.containers.values())
    assert docker.networks == {}
    assert ran(docker, 1) == tree_images(TREE_A)


def test_the_registry_serves_the_tree_read_only_and_is_gone_when_the_compose_starts(agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A), TREE_C: tree_images(TREE_C)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    run_order(node, tmp_path, 1, TREE_A, compose())
    pass_integration_test(node, tmp_path, NAME, TREE_C)
    assert [(registry.tree, registry.read_only, registry.restart) for registry in docker.registry_runs] == [
        (TREE_A, True, None), (TREE_C, True, None)]
    assert [registry_present for _, _, registry_present in docker.ups] == [False] * 4
    assert docker.registry() is None
    assert ran(docker, 1) == tree_images(TREE_A)


@pytest.mark.parametrize("failure, reason", [("pull", "^the enclave images were not pulled"),
                                             ("registry", "^the docker registry did not start")])
def test_an_environment_whose_pulls_fail_leaves_no_registry(agent, monkeypatch, tmp_path, failure, reason):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    docker.failing_pulls = {SECURELOCK} if failure == "pull" else set()
    docker.failing_registry = failure == "registry"
    node = node_on(agent, monkeypatch, tmp_path, docker)
    with pytest.raises(agent.EnclaveFailed, match=reason):
        run_order(node, tmp_path, 1, TREE_A, compose())
    assert len(docker.registry_runs) == 1 and docker.registry() is None and docker.ups == []


def test_no_image_is_pulled_before_the_registry_answers(agent, monkeypatch, tmp_path, caplog):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    with caplog.at_level(logging.INFO, logger="test"):
        run_order(node, tmp_path, 1, TREE_A, compose())
    run_at = next(index for index, command in enumerate(docker.commands) if command[:2] == ["docker", "run"])
    pull_at = next(index for index, command in enumerate(docker.commands) if command[:2] == ["docker", "pull"])
    ((asked_at, host, port, seconds),) = docker.asked
    assert run_at < asked_at <= pull_at and (host, port) == ("localhost", 5000)
    assert seconds == agent.REGISTRY_ANSWER_SECONDS == 30
    assert any(re.fullmatch(rf"Pulling the enclave images of {TREE_A} from the registry, which answered "
                            rf"\d+\.\d\d s after its start", record.getMessage()) for record in caplog.records)
    assert ran(docker, 1) == tree_images(TREE_A)


@pytest.mark.parametrize("seconds, reason", [
    (900, "the docker registry did not start - it did not answer GET /v2/ within 30 s"),
    (5, "the enclave environment did not start by its deadline")], ids=["the bound", "a deadline before the bound"])
def test_a_registry_that_does_not_answer_fails_the_start_with_no_pull_and_is_removed(
        agent, monkeypatch, tmp_path, seconds, reason):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    docker.registry_silent = True
    node = node_on(agent, monkeypatch, tmp_path, docker)
    with pytest.raises(agent.EnclaveFailed) as failed:
        run_order(node, tmp_path, 1, TREE_A, compose(), deadline=deadline_from_now(seconds))
    assert str(failed.value) == reason
    ((asked_at, _, _, waited),) = docker.asked
    assert waited == 30 if seconds == 900 else waited <= 5
    assert pulls(docker.commands) == [] and docker.ups == [] and docker.registry() is None
    assert ["docker", "rm", "-f", "-v", "registry"] in docker.commands[asked_at:]


def test_a_pull_that_fails_once_is_run_again_and_its_images_are_recorded(agent, monkeypatch, tmp_path, caplog):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    docker.failing_once = {SECURELOCK}
    node = node_on(agent, monkeypatch, tmp_path, docker)
    with caplog.at_level(logging.WARNING, logger="test"):
        run_order(node, tmp_path, 1, TREE_A, compose())
    assert pulls(docker.commands) == [LAS, SECURELOCK, SECURELOCK, TRUSTEDZONE]
    first, second = [at for reference, at in docker.pull_times if reference == SECURELOCK]
    # time.monotonic moves in steps of about 16 ms on Windows.
    assert second - first >= agent.ENCLAVE_PULL_RETRY_SECONDS - 0.02 and agent.ENCLAVE_PULL_RETRY_SECONDS == 0.05
    assert f"The pull of {SECURELOCK} exited 1 (docker pull - Error response from daemon  manifest for " \
           f"{SECURELOCK.replace(':', ' ')} not found (pull 1)); it is run once more in 0.05 s" in [
               record.getMessage() for record in caplog.records]
    assert utils.enclave_image_record(str(tmp_path)) == [(TREE_A, tree_images(TREE_A))]
    assert ran(docker, 1) == tree_images(TREE_A) and docker.registry() is None


def test_a_pull_that_fails_twice_ends_the_start_with_the_second_error(agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    docker.failing_pulls = {SECURELOCK}
    node = node_on(agent, monkeypatch, tmp_path, docker)
    with pytest.raises(agent.EnclaveFailed) as failed:
        run_order(node, tmp_path, 1, TREE_A, compose())
    assert str(failed.value) == (f"the enclave images were not pulled - Error response from daemon  manifest for "
                                 f"{SECURELOCK.replace(':', ' ')} not found (pull 2)")
    assert pulls(docker.commands) == [LAS, SECURELOCK, SECURELOCK] and docker.ups == []


def test_a_pull_ended_at_its_time_limit_is_not_run_again(agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    docker.ended_pulls = {SECURELOCK}
    node = node_on(agent, monkeypatch, tmp_path, docker)
    with pytest.raises(agent.EnclaveFailed, match=r"^the enclave images were not pulled - docker pull was ended "
                                                  r"after \d+ s$"):
        run_order(node, tmp_path, 1, TREE_A, compose())
    assert pulls(docker.commands) == [LAS, SECURELOCK] and docker.ups == []


def test_an_order_that_reuses_its_images_removes_a_registry_an_earlier_one_left(agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    run_order(node, tmp_path, 1, TREE_A, compose())
    docker.create("registry", STOCK_REGISTRY, tree=TREE_A, restart="always")
    start = len(docker.commands)
    run_order(node, tmp_path, 2, TREE_A, compose())
    commands = commands_of(docker, start)
    assert pulls(commands) == [] and not any(command[:2] == ["docker", "run"] for command in commands)
    assert [present for path, _, present in docker.ups if order_of(path) == "2"] == [False, False]
    assert docker.registry() is None
    assert ran(docker, 2) == tree_images(TREE_A)


def test_the_registry_runs_from_its_id_whatever_registry_2_names(agent, monkeypatch, tmp_path):
    assert agent.REGISTRY_IMAGE == "registry@sha256:a3d8aaa63ed8681a604f1dea0aa03f100d5895b6a58ace528858a7b332415373"
    docker = Docker({TREE_A: tree_images(TREE_A), TREE_B: tree_images(TREE_B)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    docker.holds("registry:2", image("another registry"))
    run_order(node, tmp_path, 1, TREE_B, compose())
    run_order(node, tmp_path, 2, TREE_A, compose())
    assert [command[-1] for command in docker.commands if command[:2] == ["docker", "run"]] == [STOCK_REGISTRY] * 2
    assert [registry.image for registry in docker.registry_runs] == [STOCK_REGISTRY] * 2
    assert ran(docker, 2) == tree_images(TREE_A)


def test_a_new_process_finds_its_registry_image_by_the_id_it_kept_with_registry_2_moved_and_no_hub(
        agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    assert Path(agent.REGISTRY_ID_FILE).read_text() == STOCK_REGISTRY
    # A new process: the module's state is new; registry:2 names another
    # image and Docker Hub serves none.
    monkeypatch.setattr(agent, "registry_image", {"id": None, "held": None, "pull_after": 0.0, "said": ""})
    docker.holds("registry:2", image("another registry"))
    del docker.hub["registry@" + STOCK_REGISTRY]
    assert agent.held_registry_image() == STOCK_REGISTRY
    assert pulls(docker.issued) == []
    run_order(node, tmp_path, 1, TREE_A, compose())
    assert [registry.image for registry in docker.registry_runs] == [STOCK_REGISTRY]


def test_the_object_stores_compose_names_its_image_by_digest(agent):
    lines = [line for line in (NODE / "docker" / "docker-compose-swift-stream.yml").read_text().splitlines()
             if re.match(r'^\s*"?image"?\s*:', line)]
    assert len(lines) == 1
    reference = lines[0].split(":", 1)[1].split(" #", 1)[0].strip()
    assert reference == ("registry.ethernity.cloud:443/debuggingdelight/ethernity-cloud-sdk-registry/minio/minio"
                         "@sha256:19fa0d065ec0673bc6016d9fe108a0010ccb4a44d9eda0eb65895e6977a8bc2d")
    assert agent.OBJECT_STORE_IMAGE == reference and STORE_ID == reference.split("@", 1)[1]


def test_a_tree_directory_the_agent_did_not_extract_is_fetched_again_before_it_is_served(
        agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A), TREE_C: tree_images(TREE_C)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    for tree in (TREE_A, TREE_C):
        (tmp_path / tree / utils.IMAGE_TREE_REGISTRY).mkdir(parents=True)
        (tmp_path / tree / "left-by-another").write_text("")
    run_order(node, tmp_path, 1, TREE_A, compose())
    events = [command for command in docker.commands if command[0] in ("fetch", "reuse")
              or command[:2] == ["docker", "run"]]
    assert [event[0] for event in events] == ["fetch", "docker"] and events[0] == ["fetch", TREE_A]
    assert not (tmp_path / TREE_A / "left-by-another").exists()
    assert utils.extracted_image_trees(str(tmp_path)) == [TREE_A]
    # The integration test fetches its compose, then its tree; the pull
    # reuses the tree.
    start = len(docker.commands)
    pass_integration_test(node, tmp_path, NAME, TREE_C)
    events = [command for command in commands_of(docker, start) if command[0] in ("fetch", "reuse")
              or command[:2] == ["docker", "run"]]
    assert [event[:2] for event in events] == [["fetch", TREE_COMPOSE], ["fetch", TREE_C], ["reuse", TREE_C],
                                               ["docker", "run"]]
    assert not (tmp_path / TREE_C / "left-by-another").exists()
    assert utils.extracted_image_trees(str(tmp_path)) == [TREE_A, TREE_C]
    (tmp_path / TREE_A / "extracted-by-this-agent").write_text("")
    docker.forget(tree_images(TREE_A)[SECURELOCK])
    start = len(docker.commands)
    run_order(node, tmp_path, 2, TREE_A, compose())
    commands = commands_of(docker, start)
    assert ["reuse", TREE_A] in commands and ["fetch", TREE_A] not in commands
    assert (tmp_path / TREE_A / "extracted-by-this-agent").exists()
    assert ran(docker, 2) == tree_images(TREE_A)


def test_a_tree_whose_fetch_fails_stays_named_with_its_directory_and_its_registry_never_runs(
        agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    (tmp_path / TREE_A / utils.IMAGE_TREE_REGISTRY).mkdir(parents=True)
    (tmp_path / TREE_A / utils.IMAGE_TREE_REGISTRY / "blob").write_bytes(b"extracted by this agent")
    utils.record_extracted_image_tree(str(tmp_path), TREE_A)
    node.storage = SimpleNamespace(download_many=lambda hashes, kind, attempts, delay, **bounds: False)
    with pytest.raises(agent.EnclaveFailed, match="^the image tree was not fetched"):
        run_order(node, tmp_path, 1, TREE_A, compose())
    assert utils.extracted_image_trees(str(tmp_path)) == [TREE_A]
    assert (tmp_path / TREE_A / utils.IMAGE_TREE_REGISTRY / "blob").read_bytes() == b"extracted by this agent"
    assert docker.registry_runs == [] and docker.ups == []


def test_a_stale_tree_that_is_removed_leaves_the_file_of_extracted_trees(agent, monkeypatch, tmp_path):
    """The base path is tmp_path/node/bloxberg_testnet: the pass reads it
    and its parent, tmp_path/node, which the test compares too, and nothing
    above the test's own directory but the registry image ID file."""
    docker = Docker({})
    base = tmp_path / "node" / "bloxberg_testnet"
    node = node_on(agent, monkeypatch, tmp_path, docker, base=base)
    monkeypatch.setattr(agent, "PROCESS_START", 0.0)
    for tree in (TREE_A, TREE_C):
        (base / tree / utils.IMAGE_TREE_REGISTRY).mkdir(parents=True)
        utils.record_extracted_image_tree(str(base), tree)
        os.utime(base / tree, (1_000.0, 1_000.0))
    (tmp_path / "node" / "utils.py").write_text("the agent's code")
    parent = sorted(os.listdir(tmp_path / "node"))
    node._EtnyPoXNode__remove_stale_image_trees({TREE_C})
    assert not (base / TREE_A).exists() and (base / TREE_C).exists()
    assert utils.extracted_image_trees(str(base)) == [TREE_C]
    assert sorted(os.listdir(tmp_path / "node")) == parent
    assert sorted(os.listdir(tmp_path)) == ["node", "registry-image.id"]


def test_a_compose_of_fewer_services_runs_on_the_images_its_tree_holds(agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    run_order(node, tmp_path, 1, TREE_A, compose("etny-trustedzone"))
    assert pulls(docker.commands) == [TRUSTEDZONE]
    start = len(docker.commands)
    run_order(node, tmp_path, 2, TREE_A, compose())
    assert pulls(commands_of(docker, start)) == [LAS, SECURELOCK, TRUSTEDZONE]
    start = len(docker.commands)
    run_order(node, tmp_path, 3, TREE_A, compose("etny-securelock", "etny-trustedzone"))
    assert pulls(commands_of(docker, start)) == []
    assert ran(docker, 3) == tree_images(TREE_A, SECURELOCK, TRUSTEDZONE)


def test_the_trees_beyond_those_kept_leave_with_their_ids_and_their_holder_tags(agent, monkeypatch, tmp_path):
    docker = Docker({tree: tree_images(tree) for tree in (TREE_A, TREE_B, TREE_C)})
    node = node_on(agent, monkeypatch, tmp_path, docker, keep=2)
    for order_id, tree in enumerate((TREE_A, TREE_B, TREE_C), 1):
        run_order(node, tmp_path, order_id, tree, compose())
    assert utils.enclave_image_record(str(tmp_path)) == [(TREE_C, tree_images(TREE_C)), (TREE_B, tree_images(TREE_B))]
    holders = [utils.tree_image_tag(reference, TREE_A) for reference in (LAS, SECURELOCK, TRUSTEDZONE)]
    assert [command for command in docker.commands if command[:2] == ["docker", "rmi"]] == [
        ["docker", "rmi", "--", holder] for holder in holders]
    assert not set(tree_images(TREE_A).values()) & docker.held
    assert set(tree_images(TREE_B).values()) <= docker.held
    assert utils.enclave_image_record(str(tmp_path), utils.ENCLAVE_IMAGES_LEAVING) == []
    start = len(docker.commands)
    run_order(node, tmp_path, 4, TREE_A, compose())
    assert pulls(commands_of(docker, start)) == [LAS, SECURELOCK, TRUSTEDZONE]
    assert ran(docker, 4) == tree_images(TREE_A)


def test_a_tree_that_leaves_the_record_loses_its_holders_and_ids_and_nothing_is_pruned(agent, monkeypatch, tmp_path):
    shared = image("a trustedzone two trees share")
    docker = Docker({TREE_C: tree_images(TREE_C), TREE_A: {**tree_images(TREE_A), TRUSTEDZONE: shared},
                     TREE_B: {**tree_images(TREE_B), TRUSTEDZONE: shared}, TREE_D: tree_images(TREE_D)})
    node = node_on(agent, monkeypatch, tmp_path, docker, keep=2)
    pass_integration_test(node, tmp_path, NAME, TREE_C)
    tested = tree_images(TREE_C)[LAS]
    for order_id, tree in enumerate((TREE_A, TREE_B, TREE_D), 1):
        run_order(node, tmp_path, order_id, tree, compose())
    assert [tree for tree, _ in utils.enclave_image_record(str(tmp_path))] == [TREE_D, TREE_B]
    assert not any("prune" in command for command in docker.commands)
    assert removals(docker) == [utils.tree_image_tag(reference, tree) for tree in (TREE_C, TREE_A)
                                for reference in (LAS, SECURELOCK, TRUSTEDZONE)]
    assert tested in docker.held and shared in docker.held
    assert docker.names[utils.passed_las_tag(LAS, NAME)] == tested
    assert not {tree_images(TREE_C)[SECURELOCK], tree_images(TREE_C)[TRUSTEDZONE], tree_images(TREE_A)[LAS],
                tree_images(TREE_A)[SECURELOCK]} & docker.held


def test_every_start_gives_the_kept_images_their_holder_names_again_with_no_tree_dropped(
        agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A), TREE_C: tree_images(TREE_C), TREE_D: tree_images(TREE_D)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    pass_integration_test(node, tmp_path, NAME, TREE_C)
    run_order(node, tmp_path, 1, TREE_D, compose())
    # The holder names move off the kept images (an operator's tags).
    for name in (utils.tree_image_tag(SECURELOCK, TREE_D), utils.passed_las_tag(LAS, NAME), agent.REGISTRY_HOLDER):
        docker.names[name] = image("moved")
    docker.held.add(image("moved"))
    run_order(node, tmp_path, 2, TREE_A, compose())
    assert [tree for tree, _ in utils.enclave_image_record(str(tmp_path))] == [TREE_A, TREE_D, TREE_C]
    assert docker.names[utils.tree_image_tag(SECURELOCK, TREE_D)] == tree_images(TREE_D)[SECURELOCK]
    assert docker.names[utils.passed_las_tag(LAS, NAME)] == tree_images(TREE_C)[LAS]
    assert docker.names[agent.REGISTRY_HOLDER] == STOCK_REGISTRY


def test_an_order_runs_the_first_candidates_tested_las_docker_holds_by_id(agent, monkeypatch, tmp_path):
    docker = Docker({TREE_C: tree_images(TREE_C), TREE_D: tree_images(TREE_D)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    pass_integration_test(node, tmp_path, NAME, TREE_C)
    assert las_files(tmp_path)[0].read_text() == f"{LAS}\n"
    las_files(tmp_path, OTHER_NAME)[1].write_text(kept_las(TREE_B, image("pruned las")))
    las_files(tmp_path, OTHER_NAME)[0].write_text("")
    run_order(node, tmp_path, 1, TREE_D, compose(), trustedzones=(OTHER_NAME, NAME))
    assert ran(docker, 1) == {**tree_images(TREE_D), LAS: tree_images(TREE_C)[LAS]}
    text = Path(node.order_docker_compose_file).read_text()
    assert '    entrypoint: "/las_entrypoint.sh"\n    command: "/usr/local/bin/las -a 0.0.0.0"\n' in text


@pytest.mark.parametrize("references", [(LAS, SECURELOCK, TRUSTEDZONE), (SECURELOCK, TRUSTEDZONE)],
                         ids=["a tree with a las", "a tree without one"])
def test_an_order_pulls_and_records_no_las_of_its_requests_tree(agent, monkeypatch, tmp_path, references):
    docker = Docker({TREE_C: tree_images(TREE_C), TREE_D: tree_images(TREE_D, *references)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    pass_integration_test(node, tmp_path, NAME, TREE_C)
    del docker.commands[:]
    run_order(node, tmp_path, 1, TREE_D, compose(), trustedzones=(NAME,))
    assert pulls(docker.commands) == [SECURELOCK, TRUSTEDZONE]
    assert dict(utils.enclave_image_record(str(tmp_path)))[TREE_D] == tree_images(TREE_D, SECURELOCK, TRUSTEDZONE)
    assert ran(docker, 1) == {**tree_images(TREE_D, SECURELOCK, TRUSTEDZONE), LAS: tree_images(TREE_C)[LAS]}
    # The tree's next order finds its enclaves' images by their IDs and pulls
    # nothing.
    del docker.commands[:]
    run_order(node, tmp_path, 2, TREE_D, compose(), trustedzones=(NAME,))
    assert pulls(docker.commands) == [] and ran(docker, 2) == ran(docker, 1)


def no_tested_las(agent, node, tmp_path, docker, order_id, why, tree=TREE_D):
    """Runs order `order_id` of `tree`, whose compose has a las, and asserts
    that its start ends with `why` before any `up`, no kind named."""
    before = len(docker.ups)
    with pytest.raises(agent.EnclaveFailed) as failed:
        run_order(node, tmp_path, order_id, tree, compose(), trustedzones=(NAME,))
    assert str(failed.value) == f"the order runs on no tested LAS - {why}" and failed.value.kind is None
    assert len(docker.ups) == before and ran(docker, order_id) == {}


@pytest.mark.parametrize("kept", [
    json.dumps({"id": image("held las")}), json.dumps({"tree": "", "id": image("held las")}),
    json.dumps({"tree": 7, "id": image("held las")}), json.dumps([TREE_C, image("held las")])],
    ids=["no tree", "an empty tree", "a tree that is no string", "no object"])
def test_an_id_file_that_names_no_tree_is_not_taken_by_an_order(agent, monkeypatch, tmp_path, kept):
    docker = Docker({TREE_D: tree_images(TREE_D)})
    docker.held.add(image("held las"))
    node = node_on(agent, monkeypatch, tmp_path, docker)
    las_files(tmp_path)[0].write_text(f"{LAS}\n")
    las_files(tmp_path)[1].write_text(kept)
    no_tested_las(agent, node, tmp_path, docker, 1, f"docker holds no tested LAS of {NAME}")


def test_a_tested_las_whose_tag_fails_once_is_tagged_at_the_second_try(agent, monkeypatch, tmp_path, caplog):
    docker = Docker({TREE_C: tree_images(TREE_C), TREE_D: tree_images(TREE_D)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    pass_integration_test(node, tmp_path, NAME, TREE_C)
    docker.failing_tags = {LAS}
    waits = []

    def sleep(seconds):
        waits.append(seconds)
        docker.failing_tags = set()
    monkeypatch.setattr(agent.time, "sleep", sleep)
    with caplog.at_level(logging.INFO, logger="test"):
        run_order(node, tmp_path, 1, TREE_D, compose(), trustedzones=(NAME,))
    assert waits == [agent.TESTED_LAS_AGAIN_SECONDS]
    assert ran(docker, 1) == {**tree_images(TREE_D), LAS: tree_images(TREE_C)[LAS]}
    assert len(tags_of(docker.commands, [LAS])) == 2
    messages = [record.getMessage() for record in caplog.records if record.name == "test"]
    assert (f"The order's LAS: the tested LAS of {NAME} ({tree_images(TREE_C)[LAS]}) was not tagged {LAS}; it is "
            f"tried once more in {agent.TESTED_LAS_AGAIN_SECONDS} s") in messages
    assert f"The LAS of {NAME}'s tested tree runs this order's enclaves ({tree_images(TREE_C)[LAS]})" in messages


@pytest.mark.parametrize("fails, why", [
    (lambda docker: docker.failing_tags.add(LAS),
     f"the tested LAS of {NAME} ({tree_images(TREE_C)[LAS]}) was not tagged {LAS}".replace(":", " ")),
    (lambda docker: setattr(docker, "unanswered", True), f"docker gave no answer for the tested LAS of {NAME}")],
    ids=["a tag that fails", "docker gives no answer"])
def test_a_tested_las_not_had_at_two_tries_ends_the_start_before_any_up(agent, monkeypatch, tmp_path, fails, why):
    docker = Docker({TREE_C: tree_images(TREE_C), TREE_D: tree_images(TREE_D)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    pass_integration_test(node, tmp_path, NAME, TREE_C)
    fails(docker)
    no_tested_las(agent, node, tmp_path, docker, 1, why)
    assert agent.integration_test_remeasure == set()
    docker.failing_tags, docker.unanswered = set(), False
    run_order(node, tmp_path, 2, TREE_D, compose(), trustedzones=(NAME,))
    assert ran(docker, 2)[LAS] == tree_images(TREE_C)[LAS]


def test_an_order_whose_compose_has_no_las_asks_for_no_tested_one(agent, monkeypatch, tmp_path):
    docker = Docker({TREE_D: tree_images(TREE_D)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    run_order(node, tmp_path, 1, TREE_D, compose("etny-securelock", "etny-trustedzone"), trustedzones=(NAME,))
    assert ran(docker, 1) == tree_images(TREE_D, SECURELOCK, TRUSTEDZONE)


# ------------------------------------------ the reason to take no order

def holding_node(agent, monkeypatch, tmp_path, docker, passed=(NAME,)):
    """node_on's handle as its tick asks for the tested LASes it runs orders
    with (__without_tested_las): NAME and OTHER_NAME require dcap, NAME
    alone has a test, the trustedzones of `passed` a passed one."""
    node = node_on(agent, monkeypatch, tmp_path, docker)
    monkeypatch.setattr(agent.config, "skip_integration_test", False)
    monkeypatch.setattr(agent, "integration_test_passed", {name: TREE_C for name in passed})
    node._EtnyPoXNode__replication_only = False
    node._EtnyPoXNode__integration_images = [NAME]
    return node


def asks(docker):
    """The `docker image inspect` commands of docker.commands."""
    return [command for command in docker.commands if command[:3] == ["docker", "image", "inspect"]]


def test_a_node_without_a_tested_las_has_a_reason_to_take_no_order_and_its_test_is_due(
        agent, monkeypatch, tmp_path, caplog):
    docker = Docker({TREE_C: tree_images(TREE_C)})
    node = holding_node(agent, monkeypatch, tmp_path, docker)
    with caplog.at_level(logging.INFO, logger="test"):
        assert node._EtnyPoXNode__without_tested_las() == OTHER_NAME
    assert agent.integration_test_remeasure == {NAME} and agent.integration_test_retry == {NAME: (0, 0.0)}
    assert [record.getMessage() for record in caplog.records if record.name == "test"] == [
        f"No tested LAS of {NAME} is kept; its integration test runs again"]
    # The test's pass keeps the LAS, and docker is asked again at once.
    pass_integration_test(node, tmp_path, NAME, TREE_C)
    assert node._EtnyPoXNode__without_tested_las() is None


@pytest.mark.parametrize("kept", [True, False], ids=["kept and not held by docker", "never kept"])
def test_without_integration_tests_a_tested_las_that_is_missing_makes_none_due_and_says_nothing(
        agent, monkeypatch, tmp_path, caplog, kept):
    docker = Docker({TREE_C: tree_images(TREE_C)})
    node = holding_node(agent, monkeypatch, tmp_path, docker)
    if kept:
        pass_integration_test(node, tmp_path, NAME, TREE_C)
        docker.forget(tree_images(TREE_C)[LAS])
    monkeypatch.setattr(agent.config, "skip_integration_test", True)
    due = (set(agent.integration_test_remeasure), dict(agent.integration_test_retry))
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="test"):
        assert node._EtnyPoXNode__without_tested_las() is not None
    assert (agent.integration_test_remeasure, agent.integration_test_retry) == due and NAME not in due[0]
    assert [record.getMessage() for record in caplog.records if record.name == "test"] == []


def test_the_tested_lases_are_asked_of_docker_again_by_time_by_name_and_after_a_start(agent, monkeypatch, tmp_path):
    docker = Docker({TREE_C: tree_images(TREE_C), TREE_D: tree_images(TREE_D)})
    node = holding_node(agent, monkeypatch, tmp_path, docker)
    pass_integration_test(node, tmp_path, NAME, TREE_C)
    now = [1000.0]
    monkeypatch.setattr(agent.time, "monotonic", lambda: now[0])
    without = node._EtnyPoXNode__without_tested_las
    del docker.commands[:]
    assert without() is None and len(asks(docker)) == 2
    now[0] += agent.TESTED_LAS_ASK_SECONDS - 1
    assert without() is None and len(asks(docker)) == 2
    docker.forget(tree_images(TREE_C)[LAS])
    now[0] += 1
    assert without() == OTHER_NAME and agent.integration_test_remeasure == {NAME}
    # No answer of docker leaves the one that stood.
    docker.unanswered = True
    now[0] += agent.TESTED_LAS_ASK_SECONDS
    assert without() == OTHER_NAME
    docker.unanswered = False
    docker.held.add(tree_images(TREE_C)[LAS])
    assert without() == OTHER_NAME
    now[0] += agent.TESTED_LAS_ASK_SECONDS
    assert without() is None
    docker.unanswered = True
    now[0] += agent.TESTED_LAS_ASK_SECONDS
    assert without() is None
    docker.unanswered = False
    del docker.commands[:]
    node._EtnyPoXNode__trustedzones = {NAME: "dcap"}
    assert without() is None and len(asks(docker)) == 1
    run_order(node, tmp_path, 1, TREE_D, compose(), trustedzones=(NAME,), deadline=now[0] + 900)
    docker.forget(tree_images(TREE_C)[LAS])
    assert without() == NAME


@pytest.mark.parametrize("away, answer, asked", [
    (0, True, ["inspect"]), (1, True, ["inspect", "version", "inspect"]), (2, None, ["inspect", "version"])],
    ids=["the daemon runs", "away for one ask", "away for both"])
def test_a_docker_that_is_away_is_asked_again_and_its_two_first_looks_are_none_without_the_image(
        agent, monkeypatch, tmp_path, away, answer, asked):
    """A passed test whose tested LAS docker holds: an inspect the daemon
    does not answer makes the node no reason to take no order at two looks in
    turn and no test due, and is no answer of the image at a start either."""
    docker = Docker({TREE_C: tree_images(TREE_C)})
    node = holding_node(agent, monkeypatch, tmp_path, docker)
    now = [1000.0]
    monkeypatch.setattr(agent.time, "monotonic", lambda: now[0])
    node._EtnyPoXNode__trustedzones = {NAME: "dcap"}
    pass_integration_test(node, tmp_path, NAME, TREE_C)
    las = tree_images(TREE_C)[LAS]
    del docker.commands[:]
    docker.away = away
    assert node._EtnyPoXNode__ids_held([las]) is answer
    commands = {"inspect": ["docker", "image", "inspect", las], "version": DOCKER_VERSION}
    assert docker.commands == [commands[name] for name in asked]
    assert [limit for command, limit in docker.limits[-len(asked):]] == [agent.DOCKER_INSPECT_SECONDS] * len(asked)
    docker.away = away
    assert node._EtnyPoXNode__tested_las_kept(NAME, TREE_C) is answer
    for _ in range(2):
        docker.away = away
        assert reasons(node) == []
        now[0] += agent.TESTED_LAS_ASK_SECONDS
    assert agent.integration_test_remeasure == set() and agent.integration_test_retry == {}


def reasons(node):
    """The reasons the node takes no order, with a wallet that holds enough
    and nothing else against it."""
    node._EtnyPoXNode__address = "0x" + "ab" * 20
    node._EtnyPoXNode__standing = None
    node._EtnyPoXNode__network_config = SimpleNamespace(eip1559=False, max_fee_per_gas=0, minimum_gas_at_start=0,
                                                        fee_ceiling_pause_percent=80)
    node._EtnyPoXNode__w3 = SimpleNamespace(eth=SimpleNamespace(get_balance=lambda address: 1))
    node._EtnyPoXNode__matching = SimpleNamespace(
        hold_reasons=lambda slot, fee, ceiling, percent, short, **flags: matching_rules.hold_reasons(
            slot, False, False, short, **flags))
    return node._EtnyPoXNode__matching_hold_reasons()


NO_ANSWER = "docker gives no answer whether it holds the tested LASes of the trustedzones it runs"


@pytest.mark.parametrize("held", [True, False], ids=["a tested LAS held", "none held at the last answer"])
def test_a_docker_that_gives_no_answer_to_three_looks_in_turn_is_a_reason_until_its_first_answer(
        agent, monkeypatch, tmp_path, caplog, held):
    """What docker said last stands beside it, and no test is due for it; a
    look sooner than TESTED_LAS_ASK_SECONDS after the one before counts for
    none."""
    caplog.set_level(logging.WARNING, logger="test")
    docker = Docker({TREE_C: tree_images(TREE_C)})
    node = holding_node(agent, monkeypatch, tmp_path, docker)
    now = [1000.0]
    monkeypatch.setattr(agent.time, "monotonic", lambda: now[0])
    monkeypatch.setitem(agent.registry_image, "held", True)
    pass_integration_test(node, tmp_path, NAME, TREE_C)
    if not held:
        docker.forget(tree_images(TREE_C)[LAS])
    stood = [] if held else ["docker holds no tested LAS of a trustedzone it runs"]
    assert reasons(node) == stood
    due = (set(agent.integration_test_remeasure), dict(agent.integration_test_retry))
    docker.unanswered = True
    for look in range(2):
        now[0] += agent.TESTED_LAS_ASK_SECONDS
        # The names the node runs change, and change back.
        for trustedzones in ({NAME: "dcap"}, {NAME: "dcap", OTHER_NAME: "dcap"}):
            node._EtnyPoXNode__trustedzones = trustedzones
            assert reasons(node) == stood
    now[0] += agent.TESTED_LAS_ASK_SECONDS - 1
    assert reasons(node) == stood and caplog.messages == []
    now[0] += 1
    for look in range(3):
        assert reasons(node) == stood + [NO_ANSWER]
        now[0] += agent.TESTED_LAS_ASK_SECONDS
    assert caplog.messages == [
        "Docker gave no answer to 3 looks in turn, each 300 s or more after the one before, for the tested LASes of the "
        "trustedzones this node runs: until it answers one, that is a reason the node takes no order"]
    assert (agent.integration_test_remeasure, agent.integration_test_retry) == due
    docker.unanswered = False
    assert reasons(node) == stood
    # The count begins again with docker's answer.
    docker.unanswered = True
    now[0] += agent.TESTED_LAS_ASK_SECONDS
    assert reasons(node) == stood


def test_the_looks_docker_gives_no_answer_to_count_on_in_a_new_handle_and_stay_while_the_node_runs_no_name_with_a_las(
        agent, monkeypatch, tmp_path, caplog):
    """Two looks of one handle and one of the handle the daily restart builds
    after it; then the node runs an `-unsafe` name alone, and the first one
    again, docker silent throughout."""
    caplog.set_level(logging.WARNING, logger="test")
    docker = Docker({TREE_C: tree_images(TREE_C)})
    node = holding_node(agent, monkeypatch, tmp_path, docker)
    now = [1000.0]
    monkeypatch.setattr(agent.time, "monotonic", lambda: now[0])
    monkeypatch.setitem(agent.registry_image, "held", True)
    pass_integration_test(node, tmp_path, NAME, TREE_C)
    docker.unanswered = True
    for _ in range(2):
        assert reasons(node) == [] and caplog.messages == []
        now[0] += agent.TESTED_LAS_ASK_SECONDS
    again = copy.copy(node)
    again._EtnyPoXNode__tested_las_answer, again._EtnyPoXNode__tested_las_ask_at = (None, None), 0.0
    assert reasons(again) == [NO_ANSWER] and len(caplog.messages) == 1
    runnable = again._EtnyPoXNode__runnable_trustedzones
    again._EtnyPoXNode__runnable_trustedzones = lambda: {NAME + "-unsafe"}
    for _ in range(3):
        assert reasons(again) == []
        now[0] += agent.TESTED_LAS_ASK_SECONDS
    again._EtnyPoXNode__runnable_trustedzones = runnable
    assert reasons(again) == [NO_ANSWER] and len(caplog.messages) == 1
    docker.unanswered = False
    now[0] += agent.TESTED_LAS_ASK_SECONDS
    assert reasons(again) == [] and agent._tested_las_unanswered == {}


def test_an_image_docker_does_not_hold_is_asked_for_twice_around_its_daemons_answer(agent, monkeypatch, tmp_path):
    docker = Docker({})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    docker.held.add(image("one"))
    del docker.commands[:]
    inspect = ["docker", "image", "inspect", image("one"), image("another")]
    assert node._EtnyPoXNode__ids_held([image("one"), image("another")]) is False
    assert docker.commands == [inspect, DOCKER_VERSION, inspect]
    assert node._EtnyPoXNode__ids_held([]) is False and len(docker.commands) == 3


def test_a_passed_test_is_due_at_the_start_for_a_las_docker_does_not_hold_and_not_for_a_docker_that_is_away(
        agent, monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    docker = Docker({TREE_C: tree_images(TREE_C)})
    node = holding_node(agent, monkeypatch, tmp_path, docker)
    pass_integration_test(node, tmp_path, NAME, TREE_C)
    node._EtnyPoXNode__record_store = capability.RecordStore(tmp_path / "capability.json")
    node._EtnyPoXNode__record_store.put_pass(NAME, TREE_C, time.time())
    node._EtnyPoXNode__record_store.retest_pending = lambda name: False
    node._EtnyPoXNode__mark_stale_integration_tests = lambda images: None
    docker.forget(tree_images(TREE_C)[LAS])
    docker.away = 2
    node._EtnyPoXNode__load_passed_integration_tests()
    assert agent.integration_test_passed == {NAME: TREE_C} and agent.integration_test_remeasure == set()
    node._EtnyPoXNode__load_passed_integration_tests()
    assert agent.integration_test_remeasure == {NAME}
    assert f"Integration test of {NAME}: its tested LAS is not kept; it runs again" in caplog.messages


def test_an_unsafe_trustedzone_and_one_tested_without_a_las_are_no_reason(agent, monkeypatch, tmp_path):
    docker = Docker({TREE_D: tree_images(TREE_D, SECURELOCK, TRUSTEDZONE)})
    unsafe = NAME + utils.UNSAFE_TRUSTEDZONE_SUFFIX
    node = holding_node(agent, monkeypatch, tmp_path, docker, passed=(unsafe,))
    node._EtnyPoXNode__trustedzones = {unsafe: "sgx", NAME: "dcap"}
    node._EtnyPoXNode__integration_images = [unsafe, NAME]
    del docker.commands[:]
    assert node._EtnyPoXNode__without_tested_las() is None and docker.commands == []
    pass_integration_test(node, tmp_path, NAME, TREE_D, compose("etny-securelock", "etny-trustedzone"))
    agent.integration_test_passed[NAME] = TREE_D
    del docker.commands[:]
    assert node._EtnyPoXNode__without_tested_las() is None and docker.commands == []
    assert agent.integration_test_remeasure == set()


@pytest.mark.parametrize("las_file", ["", "\n"], ids=["empty", "white space"])
def test_a_las_file_of_a_tree_without_a_las_is_kept(agent, monkeypatch, tmp_path, las_file):
    docker = Docker({})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    las_files(tmp_path)[0].write_text(las_file)
    assert node._EtnyPoXNode__tested_las_kept(NAME, TREE_C) is True
    assert docker.commands == []


def test_a_tested_las_id_docker_holds_is_kept(agent, monkeypatch, tmp_path):
    docker = Docker({})
    docker.held.add(image("tested las"))
    node = node_on(agent, monkeypatch, tmp_path, docker)
    las_files(tmp_path)[0].write_text(f"{LAS}\n")
    las_files(tmp_path)[1].write_text(kept_las(TREE_C, image("tested las")))
    assert node._EtnyPoXNode__tested_las_kept(NAME, TREE_C) is True
    assert docker.commands == [["docker", "image", "inspect", image("tested las")]]


@pytest.mark.parametrize("id_file", [None, kept_las(TREE_C, image("pruned")), kept_las(TREE_D, image("another"))],
                         ids=["no ID file", "an ID docker does not hold", "another tree's"])
def test_the_tested_trees_las_id_docker_holds_is_kept_with_its_holder_tag(agent, monkeypatch, tmp_path, id_file):
    docker = Docker({})
    las = tree_images(TREE_C)[LAS]
    docker.held.add(las)
    node = node_on(agent, monkeypatch, tmp_path, docker)
    las_files(tmp_path)[0].write_text("  las:\n    container_name: las\n    image: localhost:5000/etny-las\n")
    if id_file is not None:
        las_files(tmp_path)[1].write_text(id_file)
    docker.held.add(image("another"))
    utils.record_enclave_image_tree(str(tmp_path), TREE_C, 5, {LAS: las})
    assert node._EtnyPoXNode__tested_las_kept(NAME, TREE_C) is True
    assert json.loads(las_files(tmp_path)[1].read_text()) == {"tree": TREE_C, "id": las}
    assert ["docker", "tag", "--", las, utils.passed_las_tag(LAS, NAME)] in docker.commands
    assert docker.names[utils.passed_las_tag(LAS, NAME)] == las and inspected_names(docker) == []


def earlier_agents_las(tmp_path, docker):
    """A node of an earlier agent: its record lists TREE_C with no IDs and
    docker holds the tested and tree tags it wrote."""
    las_files(tmp_path)[0].write_text(f"{LAS}\n")
    (tmp_path / utils.ENCLAVE_IMAGES_MARKER).write_text(f'["{TREE_C}"]')
    docker.holds(utils.passed_las_tag(LAS, NAME), image("earlier las"))
    docker.holds(utils.tree_image_tag(LAS, TREE_C), image("earlier las"))


def an_id_file_of_another_shape(tmp_path, docker):
    """An ID file whose ID docker would look up as a name, and a name of
    that text."""
    las_files(tmp_path)[0].write_text(f"{LAS}\n")
    las_files(tmp_path)[1].write_text(kept_las(TREE_C, "sha256:" + "A" * 64))
    docker.holds("sha256:" + "A" * 64, image("named"))


def ids_docker_does_not_hold(tmp_path, docker):
    las_files(tmp_path)[0].write_text(f"{LAS}\n")
    las_files(tmp_path)[1].write_text(kept_las(TREE_C, image("pruned")))
    utils.record_enclave_image_tree(str(tmp_path), TREE_C, 5, {LAS: image("pruned too")})


def an_id_file_that_names_another_tree(tmp_path, docker):
    """An ID file whose ID docker holds that names a tree other than the
    tested tree, which the record gives no ID."""
    las_files(tmp_path)[0].write_text(f"{LAS}\n")
    las_files(tmp_path)[1].write_text(kept_las(TREE_D, image("tested las of another tree")))
    docker.held.add(image("tested las of another tree"))
    utils.record_enclave_image_tree(str(tmp_path), TREE_C, 5, {})


@pytest.mark.parametrize("setup", [
    lambda tmp_path, docker: None,
    lambda tmp_path, docker: las_files(tmp_path)[0].write_text(f"{LAS}\n"),
    ids_docker_does_not_hold,
    an_id_file_of_another_shape,
    earlier_agents_las,
    an_id_file_that_names_another_tree,
], ids=["no LAS file", "no ID", "IDs docker does not hold", "an ID file of another shape", "an earlier agent's tags",
        "an ID file of another tree"])
def test_a_tested_las_without_an_id_docker_holds_is_not_kept(agent, monkeypatch, tmp_path, setup):
    docker = Docker({})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    setup(tmp_path, docker)
    id_file = las_files(tmp_path)[1]
    before = id_file.read_text() if id_file.exists() else None
    assert node._EtnyPoXNode__tested_las_kept(NAME, TREE_C) is False
    assert (id_file.read_text() if id_file.exists() else None) == before
    assert not any(command[:2] == ["docker", "tag"] for command in docker.commands)
    assert inspected_names(docker) == []


def test_a_passed_test_whose_record_holds_no_las_id_keeps_no_tested_las(agent, monkeypatch, tmp_path, caplog):
    docker = Docker({TREE_C: tree_images(TREE_C)})
    docker.inspect_answers = {LAS: (0, "")}
    node = node_on(agent, monkeypatch, tmp_path, docker)
    with caplog.at_level(logging.WARNING, logger="test"):
        pass_integration_test(node, tmp_path, NAME, TREE_C)
    assert not las_files(tmp_path)[0].exists() and not las_files(tmp_path)[1].exists()
    warnings = [record.getMessage() for record in caplog.records if record.name == "test"]
    assert warnings.count(f"Integration test of {NAME}: the record holds no image ID for its LAS image {LAS}; "
                          f"the tested LAS is not kept") == 1
    assert utils.passed_las_tag(LAS, NAME) not in docker.names
    assert node._EtnyPoXNode__tested_las_kept(NAME, TREE_C) is False


def test_a_pass_on_a_tree_without_a_las_removes_an_earlier_id_file(agent, monkeypatch, tmp_path):
    docker = Docker({TREE_C: tree_images(TREE_C), TREE_D: tree_images(TREE_D, SECURELOCK, TRUSTEDZONE),
                     TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    pass_integration_test(node, tmp_path, NAME, TREE_C)
    assert json.loads(las_files(tmp_path)[1].read_text()) == {"tree": TREE_C, "id": tree_images(TREE_C)[LAS]}
    pass_integration_test(node, tmp_path, NAME, TREE_D, compose("etny-securelock", "etny-trustedzone"))
    assert las_files(tmp_path)[0].read_text() == "" and not las_files(tmp_path)[1].exists()
    assert node._EtnyPoXNode__tested_las_kept(NAME, TREE_D) is True
    no_tested_las(agent, node, tmp_path, docker, 1, f"docker holds no tested LAS of {NAME}", tree=TREE_A)


def test_a_pass_whose_las_id_was_not_read_removes_both_files(agent, monkeypatch, tmp_path, caplog):
    docker = Docker({TREE_C: tree_images(TREE_C), TREE_D: tree_images(TREE_D), TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    pass_integration_test(node, tmp_path, NAME, TREE_C)
    assert las_files(tmp_path)[0].exists() and las_files(tmp_path)[1].exists()
    docker.inspect_answers = {LAS: (0, "")}
    with caplog.at_level(logging.WARNING, logger="test"):
        pass_integration_test(node, tmp_path, NAME, TREE_D)
    assert not las_files(tmp_path)[0].exists() and not las_files(tmp_path)[1].exists()
    warnings = [record.getMessage() for record in caplog.records if record.name == "test"]
    assert warnings.count(f"Integration test of {NAME}: the record holds no image ID for its LAS image {LAS}; "
                          f"the tested LAS is not kept") == 1
    assert node._EtnyPoXNode__tested_las_kept(NAME, TREE_D) is False
    docker.inspect_answers = {}
    agent.integration_test_passed[NAME] = TREE_D
    no_tested_las(agent, node, tmp_path, docker, 1, f"docker holds no tested LAS of {NAME}", tree=TREE_A)
    assert agent.integration_test_remeasure == {NAME}


def test_an_order_whose_tested_las_docker_does_not_hold_says_so_and_makes_the_test_due(
        agent, monkeypatch, tmp_path, caplog):
    docker = Docker({TREE_C: tree_images(TREE_C), TREE_D: tree_images(TREE_D)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    pass_integration_test(node, tmp_path, NAME, TREE_C)
    assert NAME not in agent.integration_test_remeasure
    docker.forget(tree_images(TREE_C)[LAS])
    with caplog.at_level(logging.INFO, logger="test"):
        no_tested_las(agent, node, tmp_path, docker, 1, f"docker holds no tested LAS of {NAME}")
    messages = [record.getMessage() for record in caplog.records if record.name == "test"]
    assert messages.count(f"The tested LAS of {NAME} ({tree_images(TREE_C)[LAS]}) is not held by docker; its "
                          f"integration test runs again") == 1
    assert NAME in agent.integration_test_remeasure and agent.integration_test_retry[NAME] == (0, 0.0)
    agent.integration_test_retry[NAME] = (1, 1e12)
    no_tested_las(agent, node, tmp_path, docker, 2, f"docker holds no tested LAS of {NAME}")
    assert agent.integration_test_retry[NAME] == (1, 1e12)


def registry_lines(caplog):
    """The log lines that say whether docker holds the registry image."""
    return [record.getMessage() for record in caplog.records
            if record.getMessage().startswith("Docker holds") and "registry image" in record.getMessage()]


def without_the_registry_image(docker):
    """Docker holds no registry image, and Docker Hub does not serve it."""
    docker.forget(STOCK_REGISTRY)
    del docker.hub["registry@" + STOCK_REGISTRY]


def test_a_registry_image_held_at_the_start_is_not_pulled_and_the_registry_runs_from_its_id(
        agent, monkeypatch, tmp_path, caplog):
    caplog.set_level(logging.INFO)
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker, start=False)
    assert agent.held_registry_image() == STOCK_REGISTRY
    assert pulls(docker.commands) == [] and docker.names[agent.REGISTRY_HOLDER] == STOCK_REGISTRY
    assert registry_lines(caplog) == [f"Docker holds the registry image {agent.REGISTRY_IMAGE} as {STOCK_REGISTRY}: "
                                      f"orders are placed"]
    run_order(node, tmp_path, 1, TREE_A, compose())
    assert [command[-1] for command in docker.commands if command[:2] == ["docker", "run"]] == [STOCK_REGISTRY]
    assert pulls(docker.commands) == [LAS, SECURELOCK, TRUSTEDZONE]
    assert ran(docker, 1) == tree_images(TREE_A)
    assert len(registry_lines(caplog)) == 1


def test_an_order_placed_before_the_registry_image_is_lost_fails_as_a_registry_that_does_not_start(
        agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    without_the_registry_image(docker)
    with pytest.raises(agent.EnclaveFailed, match="^the docker registry did not start - docker holds no registry image"):
        run_order(node, tmp_path, 1, TREE_A, compose())
    assert docker.registry_runs == [] and docker.ups == [] and docker.registry() is None
    assert pulls(docker.commands) == [agent.REGISTRY_IMAGE]


def test_an_integration_test_the_missing_registry_image_holds_back_waits_says_why_and_does_not_settle(
        agent, monkeypatch, tmp_path, caplog):
    docker = Docker({})
    without_the_registry_image(docker)
    node = node_on(agent, monkeypatch, tmp_path, docker, start=False)
    monkeypatch.setattr(agent, "integration_test_passed", {})
    started = []
    node._EtnyPoXNode__run_integration_test = lambda image, deadline: started.append(image)
    with caplog.at_level(logging.WARNING, logger="test"):
        assert node._EtnyPoXNode__run_integration_test_if_due(NAME) is False
    assert started == []
    failures, due_at = agent.integration_test_retry[NAME]
    assert failures == 0 and 0 < due_at - time.monotonic() <= agent.REGISTRY_TEST_WAIT_SECONDS
    assert [record.getMessage() for record in caplog.records if record.name == "test"] == [
        f"Integration test of {NAME} waits: docker holds no registry image (the last pull: Error response from "
        f"daemon: manifest for {agent.REGISTRY_IMAGE} not found); it is tried again in "
        f"{agent.REGISTRY_TEST_WAIT_SECONDS} s"]
    agent.integration_test_retry[NAME] = (0, 0.0)
    docker.holds("registry:2", STOCK_REGISTRY)
    assert node._EtnyPoXNode__run_integration_test_if_due(NAME) is True
    assert started == [NAME]


def test_the_removals_of_an_order_and_of_its_registry_carry_v(agent, monkeypatch, tmp_path):
    """An order that pulls its tree and whose compose fails at `up`, a
    container of the project left under another name: the start's removal
    of the named containers, the removal of the project's containers by
    label and the registry's removal each remove the containers' anonymous
    volumes (`-v`)."""
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    docker.create("leftover", image("left"), project=agent.ENCLAVE_COMPOSE_PROJECT, service="etny-trustedzone")
    leftover = docker.containers["leftover"].id
    docker.failing_up = True
    with pytest.raises(agent.EnclaveFailed):
        run_order(node, tmp_path, 1, TREE_A, compose())
    removals = [command for command in docker.issued if command[:2] == ["docker", "rm"]]
    assert all(command[2:4] == ["-f", "-v"] for command in removals)
    assert ["docker", "rm", "-f", "-v", agent.REGISTRY_CONTAINER] in removals
    assert [command for command in removals if leftover in command] and "leftover" not in docker.containers


def test_the_registry_images_pull_runs_outside_the_lock_while_another_thread_reads_its_state(
        agent, monkeypatch, tmp_path):
    """One thread pulls the registry image docker does not hold; while its
    pull runs, the main thread takes registry_image_lock at once and asks
    for the image: it is answered with none and pulls nothing (the next
    pull is not due); the first thread's pull then ends with the image
    held."""
    docker = Docker({})
    docker.forget(STOCK_REGISTRY)
    node_on(agent, monkeypatch, tmp_path, docker, start=False)
    pulling, release = threading.Event(), threading.Event()

    def during_pull(docker, reference):
        pulling.set()
        release.wait(30)

    docker.during_pull = during_pull
    answers = {}
    first = threading.Thread(target=lambda: answers.setdefault("first", agent.held_registry_image()))
    first.start()
    try:
        assert pulling.wait(30)
        assert agent.registry_image_lock.acquire(timeout=5)
        agent.registry_image_lock.release()
        assert agent.held_registry_image() is None
        assert not release.is_set() and first.is_alive()
    finally:
        release.set()
        first.join(30)
    assert answers["first"] == STOCK_REGISTRY
    assert pulls(docker.issued) == [agent.REGISTRY_IMAGE]


def test_a_start_whose_test_the_missing_registry_image_holds_back_leaves_the_networks_tests_unsettled(
        agent, monkeypatch, tmp_path):
    """The handle's start (__run_start_integration_tests) with docker
    holding no registry image: the network's tests are not settled
    (tests_settled), and no test ran. Once docker holds the image, the
    retry (__maybe_retry_integration_tests) runs the tests and settles
    them."""
    docker = Docker({})
    without_the_registry_image(docker)
    node = node_on(agent, monkeypatch, tmp_path, docker, start=False)
    monkeypatch.setattr(agent, "integration_tests_settled", {})
    monkeypatch.setattr(agent, "integration_test_passed", {})
    monkeypatch.setattr(agent.config, "skip_integration_test", False)
    started = []
    node._EtnyPoXNode__network_config = SimpleNamespace(name="bloxberg_testnet", probe_image="")
    node._EtnyPoXNode__replication_only = False
    node._EtnyPoXNode__load_passed_integration_tests = lambda: None
    node._EtnyPoXNode__stopped_on_unsafe_only_platform = lambda: False
    node._EtnyPoXNode__log_runnable_trustedzones = lambda: None
    node._EtnyPoXNode__run_integration_test = lambda image, deadline: started.append(image)
    node._EtnyPoXNode__run_start_integration_tests()
    assert not agent.tests_settled("bloxberg_testnet").is_set() and started == []
    docker.holds("registry:2", STOCK_REGISTRY)
    agent.integration_test_retry.update({NAME: (0, 0.0), OTHER_NAME: (0, 0.0)})
    node._EtnyPoXNode__last_registry_check_at = time.monotonic()
    node._EtnyPoXNode__maybe_retry_integration_tests()
    assert agent.tests_settled("bloxberg_testnet").is_set() and started == [NAME, OTHER_NAME]


def test_a_dropped_entry_of_an_earlier_agent_loses_no_name_outside_localhost_5000(agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker, keep=1)
    # An earlier agent recorded tree B with references a compose named:
    # registry:2 and the object store's tag, at the IDs the node holds them.
    (tmp_path / utils.ENCLAVE_IMAGES_MARKER).write_text(json.dumps([
        {"tree": TREE_B, "images": {"registry:2": STOCK_REGISTRY, STORE_TAG: STORE_ID,
                                    "registry.example/other:1": image("operator's")}}]))
    docker.holds("registry.example/other:1", image("operator's"))
    run_order(node, tmp_path, 1, TREE_A, compose())
    assert [tree for tree, _ in utils.enclave_image_record(str(tmp_path))] == [TREE_A]
    assert not {"registry:2", STORE_TAG, "registry.example/other:1"} & set(removals(docker))
    assert docker.names["registry.example/other:1"] == image("operator's")
    assert docker.names["registry:2"] == STOCK_REGISTRY and docker.names[STORE_TAG] == STORE_ID


def test_a_dropped_trees_image_that_no_name_holds_is_removed_by_its_id_and_only_where_the_stores_read_answered(
        agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A), TREE_B: tree_images(TREE_B)})
    node = node_on(agent, monkeypatch, tmp_path, docker, keep=1)
    run_order(node, tmp_path, 1, TREE_A, compose())
    nameless = tree_images(TREE_A)[SECURELOCK]
    # A name of another tool holds A's securelock beside the agent's names;
    # the agent's names go with A's drop, and the other name later.
    docker.names["another-tool/held:1"] = nameless
    docker.inspect_answers = {agent.OBJECT_STORE_IMAGE: (None, "")}
    run_order(node, tmp_path, 2, TREE_B, compose())
    assert nameless in docker.held and nameless not in removals(docker)
    assert dict(utils.enclave_image_record(str(tmp_path), utils.ENCLAVE_IMAGES_LEAVING))[TREE_A] == {
        SECURELOCK: nameless}
    del docker.names["another-tool/held:1"]
    docker.inspect_answers = {}
    run_order(node, tmp_path, 3, TREE_B, compose())
    assert ["docker", "rmi", "--", nameless] in docker.commands and nameless not in docker.held
    assert utils.enclave_image_record(str(tmp_path), utils.ENCLAVE_IMAGES_LEAVING) == []


def test_a_dropped_trees_reference_that_names_the_tested_las_is_not_removed(agent, monkeypatch, tmp_path):
    fillers = [utils.unixfs_cid(f"tested las filler {number}".encode()) for number in range(2)]
    docker = Docker({TREE_C: tree_images(TREE_C), **{tree: tree_images(tree, SECURELOCK, TRUSTEDZONE)
                                                     for tree in fillers}})
    node = node_on(agent, monkeypatch, tmp_path, docker, keep=1)
    pass_integration_test(node, tmp_path, NAME, TREE_C)
    tested = tree_images(TREE_C)[LAS]
    run_order(node, tmp_path, 1, fillers[0], compose("etny-securelock", "etny-trustedzone"))
    assert [tree for tree, _ in utils.enclave_image_record(str(tmp_path))] == [fillers[0]]
    assert docker.names[LAS] == tested and LAS not in removals(docker)
    assert docker.names[utils.passed_las_tag(LAS, NAME)] == tested


def network_folders(tmp_path):
    """(this network's base path, another network's folder): the folders
    node/bloxberg_testnet_pox20 and node/polygon_amoy_pox20 under
    `tmp_path`."""
    return tmp_path / "node" / "bloxberg_testnet_pox20", tmp_path / "node" / "polygon_amoy_pox20"


@pytest.mark.parametrize("same_tree", [True, False], ids=["the same tree", "the image under another tree"])
def test_a_dropped_trees_image_another_networks_record_keeps_is_not_removed(agent, monkeypatch, tmp_path, same_tree):
    base, other = network_folders(tmp_path)
    other.mkdir(parents=True)
    images_a = tree_images(TREE_A)
    entry = ({"tree": TREE_A, "images": images_a} if same_tree
             else {"tree": TREE_D, "images": {SECURELOCK: images_a[SECURELOCK]}})
    (other / utils.ENCLAVE_IMAGES_MARKER).write_text(json.dumps([entry]))
    docker = Docker({TREE_A: images_a, TREE_B: tree_images(TREE_B)})
    node = node_on(agent, monkeypatch, tmp_path, docker, keep=1, base=base)
    run_order(node, tmp_path, 1, TREE_A, compose())
    run_order(node, tmp_path, 2, TREE_B, compose())
    assert [tree for tree, _ in utils.enclave_image_record(str(base))] == [TREE_B]
    assert images_a[SECURELOCK] in docker.held
    if same_tree:
        assert removals(docker) == []
        for reference, kept_id in images_a.items():
            assert docker.names[utils.tree_image_tag(reference, TREE_A)] == kept_id
    else:
        assert docker.names[utils.tree_image_tag(SECURELOCK, TREE_D)] == images_a[SECURELOCK]
        assert removals(docker) == [utils.tree_image_tag(reference, TREE_A)
                                    for reference in (LAS, SECURELOCK, TRUSTEDZONE)]


@pytest.mark.parametrize("unreadable", ["record", "id file", "folder"],
                         ids=["a record that is no JSON", "an ID file of another shape", "a file in its place"])
def test_a_network_folder_that_cannot_be_read_keeps_the_leaving_trees_for_the_next_drop(
        agent, monkeypatch, tmp_path, caplog, unreadable):
    base, other = network_folders(tmp_path)
    if unreadable == "folder":
        other.parent.mkdir(parents=True)
        other.write_text("")
    else:
        other.mkdir(parents=True)
        if unreadable == "record":
            (other / utils.ENCLAVE_IMAGES_MARKER).write_text("[not json")
        else:
            (other / "las-tested-etny-pynithy.id").write_text("{}")
    docker = Docker({TREE_A: tree_images(TREE_A), TREE_B: tree_images(TREE_B)})
    node = node_on(agent, monkeypatch, tmp_path, docker, keep=1, base=base)
    with caplog.at_level(logging.WARNING, logger="test"):
        run_order(node, tmp_path, 1, TREE_A, compose())
        run_order(node, tmp_path, 2, TREE_B, compose())
    assert [tree for tree, _ in utils.enclave_image_record(str(base))] == [TREE_B]
    assert removals(docker) == []
    assert set(tree_images(TREE_A).values()) <= docker.held
    warnings = [record.getMessage() for record in caplog.records if record.name == "test"]
    assert [warning.split(" (")[0] for warning in warnings] == [
        f"Enclave images of {TREE_A} left the record; none is removed in this drop: a network folder cannot be read"]
    assert "polygon_amoy_pox20" in warnings[0]
    assert [tree for tree, _ in utils.enclave_image_record(str(base), utils.ENCLAVE_IMAGES_LEAVING)] == [TREE_A]
    # The folder is read again: the next start removes what tree A left.
    if unreadable == "folder":
        other.unlink()
    else:
        for name in os.listdir(other):
            (other / name).unlink()
    run_order(node, tmp_path, 3, TREE_B, compose())
    assert removals(docker) == [utils.tree_image_tag(reference, TREE_A) for reference in (LAS, SECURELOCK, TRUSTEDZONE)]
    assert not set(tree_images(TREE_A).values()) & docker.held
    assert utils.enclave_image_record(str(base), utils.ENCLAVE_IMAGES_LEAVING) == []


def test_an_up_ended_at_its_bound_fails_the_start_and_removes_what_it_made(agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    docker.up_ended = True
    docker.create("made-by-the-ended-up", tree_images(TREE_A)[LAS], project=agent.ENCLAVE_COMPOSE_PROJECT,
                  service="las")
    with pytest.raises(agent.EnclaveFailed, match="^the enclave containers did not start - docker-compose up was "
                                                  "ended after"):
        run_order(node, tmp_path, 1, TREE_A, compose())
    assert not any(container.project == agent.ENCLAVE_COMPOSE_PROJECT for container in docker.containers.values())
    assert docker.networks == {} and docker.registry() is None
    assert [limit for command, limit in docker.limits if command[:1] == ["docker-compose"]] == [
        pytest.approx(agent.ENCLAVE_UP_SECONDS, abs=1)]


def test_a_start_deadline_that_passes_among_the_pulls_ends_the_start_and_removes_the_registry(
        agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    docker.during_pull = lambda docker, reference: time.sleep(0.3)
    with pytest.raises(agent.EnclaveFailed, match="^the enclave environment did not start by its deadline$"):
        run_order(node, tmp_path, 1, TREE_A, compose(), deadline=deadline_from_now(0.2))
    assert pulls(docker.commands) == [LAS] and docker.registry() is None and docker.ups == []
    pull_limits = [limit for command, limit in docker.limits if command[:2] == ["docker", "pull"]]
    # The pull's limit is the deadline less time.monotonic(), a difference
    # of floats that can pass 0.2 by a rounding where the clock reads the
    # same value twice.
    assert len(pull_limits) == 1 and 0 < pull_limits[0] <= 0.2 + 1e-6
    assert [limit for command, limit in docker.limits if command[:3] == ["docker", "rm", "-f"]
            and "registry" in command][-1] == agent.DOCKER_CHANGE_SECONDS


def test_a_start_whose_deadline_has_passed_starts_nothing(agent, monkeypatch, tmp_path):
    docker = Docker({TREE_A: tree_images(TREE_A)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    with pytest.raises(agent.EnclaveFailed, match="^the enclave environment did not start by its deadline$"):
        run_order(node, tmp_path, 1, TREE_A, compose(), deadline=deadline_from_now(-1))
    assert pulls(docker.commands) == [] and docker.registry_runs == [] and docker.ups == []


def write_record(node, tmp_path, tree):
    utils.record_enclave_image_tree(str(tmp_path), tree, 5, {LAS: tree_images(tree)[LAS]})


def write_extracted(node, tmp_path, tree):
    utils.record_extracted_image_tree(str(tmp_path), tree)


def write_id_file(node, tmp_path, tree):
    node._EtnyPoXNode__keep_tested_las(NAME, tree, LAS, tree_images(tree)[LAS])


def write_las_file(node, tmp_path, tree):
    """A pass of trustedzone NAME's integration test on `tree`: TREE_C's
    compose has a las service, any other none, so its pass writes the empty
    LAS file alone."""
    text = None if tree == TREE_C else compose("etny-securelock", "etny-trustedzone")
    pass_integration_test(node, tmp_path, NAME, tree, text)


@pytest.mark.parametrize("write, name", [
    (write_record, utils.ENCLAVE_IMAGES_MARKER), (write_extracted, utils.EXTRACTED_TREES_MARKER),
    (write_id_file, "las-tested-etny-pynithy.id"), (write_las_file, "las-tested-etny-pynithy.yml"),
], ids=["the record", "the file of extracted trees", "the tested LAS's ID file", "the tested LAS's file"])
def test_a_write_of_an_agents_file_that_stops_before_its_end_leaves_the_earlier_file_whole(
        agent, monkeypatch, tmp_path, write, name):
    docker = Docker({TREE_C: tree_images(TREE_C), TREE_D: tree_images(TREE_D, SECURELOCK, TRUSTEDZONE)})
    node = node_on(agent, monkeypatch, tmp_path, docker)
    write(node, tmp_path, TREE_C)
    earlier = (tmp_path / name).read_bytes()
    assert earlier
    failing, mkstemp, fsync = set(), utils.tempfile.mkstemp, utils.os.fsync

    def failing_mkstemp(prefix, suffix, dir):
        descriptor, path = mkstemp(prefix=prefix, suffix=suffix, dir=dir)
        if prefix == f"{name}.":
            failing.add(descriptor)
        return descriptor, path

    def failing_fsync(descriptor):
        if descriptor in failing:
            raise OSError(28, "No space left on device")
        return fsync(descriptor)

    monkeypatch.setattr(utils.tempfile, "mkstemp", failing_mkstemp)
    monkeypatch.setattr(utils.os, "fsync", failing_fsync)
    try:
        write(node, tmp_path, TREE_D)
    except OSError:
        pass
    assert failing
    assert (tmp_path / name).read_bytes() == earlier
    assert not [entry for entry in os.listdir(tmp_path) if entry.endswith(".writing")]
