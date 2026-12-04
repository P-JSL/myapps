# Added only in this pilot's disposable third unpacked package.
def _pilot_mp4_metadata_downloader(module, options, url, youtube, quality, output):
    port = os.environ.get("MYAPPS_OWNED_MP4_REGISTRY_PILOT", "")
    if (youtube or quality != "highest" or output != "mp4"
            or not re.fullmatch(r"[1-9][0-9]{0,4}", port)
            or not 1 <= int(port) <= 65535
            or not re.fullmatch(fr"http://127\.0\.0\.1:{port}/job-[-a-z0-9]{{1,64}}/owned\.mp4", url)):
        return module.YoutubeDL(options)

    from yt_dlp.extractor.generic import GenericIE
    downloader = module.YoutubeDL(options, auto_init=False)
    downloader.add_info_extractor(GenericIE())

    class DeferredRegistry(dict):
        """Reinstall the pinned default registry before a non-Generic lookup/iteration."""
        def full(self):
            if downloader._ies is self:
                # Use the genuine unmodified initializer, including its exact
                # registration order. Keep the actual Generic instance it
                # already selected just as the default path does after a GET.
                downloader._ies = {}
                downloader.add_default_info_extractors()
                downloader._ies["Generic"] = downloader._ies_instances["Generic"]
            return downloader._ies

        def __contains__(self, key):
            return super().__contains__(key) if key == "Generic" else key in self.full()

        def __getitem__(self, key):
            return super().__getitem__(key) if key == "Generic" else self.full()[key]

        def values(self):
            return self.full().values()

        def items(self):
            return self.full().items()

    registry = DeferredRegistry(downloader._ies)
    downloader._ies = registry
    open_request = downloader.urlopen

    def same_response_or_default(request):
        # Never own the network request: stock urlopen gets the same request
        # with its original headers, credentials, redirect and error handling.
        response = open_request(request)
        if (response.url != url or response.status != 200
                or response.headers.get("Content-Type", "").strip().lower() != "video/mp4"):
            registry.full()
        return response

    downloader.urlopen = same_response_or_default
    return downloader


