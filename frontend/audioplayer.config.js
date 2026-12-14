/**
 * Audioplayer config component
 * Handle audioplayer application configuration
 */
angular
.module('Cleep')
.directive('audioplayerConfigComponent', ['$rootScope', 'cleepService', 'toastService', 'audioplayerService', '$mdDialog',
function($rootScope, cleepService, toast, audioplayerService, $mdDialog) {

    var audioplayerConfigController = function($scope) {
        var self = this;
        self.audioplayerService = audioplayerService;
        self.formats = [
            { label: 'mp3', value: 'audio/mpeg' },
            { label: 'aac', value: 'audio/aac' },
            { label: 'ogg', value: 'audio/ogg' },
            { label: 'flac', value: 'audio/flac' },
        ];
        self.selectedFormat = 'audio/mpeg';
        self.url = '';
        self.trackIndex = 0;
        self.selectedPlayerId = undefined;
        self.volume = 100;
        self.repeat = false;
        self.playerIndex = null;
        self.players = [];
        self.fadeInMs = 0;
        self.fadeOutMs = 0;
        self.crossfadeMs = 0;

        self.$onInit = function() {
            cleepService.getModuleConfig('audioplayer');
            audioplayerService.refreshPlayers();
            self.playerControls = [
                { icon: 'skip-previous', tooltip: 'Play previous track', click: self.previous },
                { icon: 'play-pause', tooltip: 'Toggle play/pause', click: self.pause },
                { icon: 'stop', tooltip: 'Stop playback', click: self.stop },
                { icon: 'skip-next', tooltip: 'Play next track', click: self.next },
            ];
        };

        self.saveFade = function() {
            audioplayerService.setFade(Number(self.fadeInMs) || 0, Number(self.fadeOutMs) || 0)
                .then((response) => {
                    if (response && response.error) {
                        toast.error('Unable to save fade settings');
                        throw new Error('fade');
                    }
                    return audioplayerService.setCrossfade(Number(self.crossfadeMs) || 0);
                })
                .then((response) => {
                    if (response && response.error) {
                        toast.error('Unable to save crossfade settings');
                        return;
                    }
                    return cleepService.reloadModuleConfig('audioplayer');
                })
                .then(() => {
                    toast.success('Fade settings saved');
                })
                .catch((error) => {
                    if (error && error.message !== 'fade') {
                        toast.error('Unable to save fade settings');
                    }
                });
        };

        self._playerId = function(item) {
            return (item && item.playerId) || self.selectedPlayerId;
        };

        self.play = function() {
            audioplayerService.play(self.url, self.selectedFormat);
        };

        self.pause = function(item) {
            audioplayerService.pause(self._playerId(item));
        };

        self.stop = function(item) {
            audioplayerService.stop(self._playerId(item));
            if (!item || item.playerId === self.selectedPlayerId) {
                self.cancelDialog();
            }
        };

        self.next = function(item) {
            audioplayerService.next(self._playerId(item));
        };

        self.previous = function(item) {
            audioplayerService.previous(self._playerId(item));
        };

        self.setVolume = function() {
            audioplayerService.setVolume(self.selectedPlayerId, self.volume);
        };

        self.setRepeat = function() {
            audioplayerService.setRepeat(self.selectedPlayerId, self.repeat);
        };

        self.shufflePlaylist = function() {
            audioplayerService.shufflePlaylist(self.selectedPlayerId)
                .then((response) => {
                    if (response.error) {
                        return;
                    }
                    self.loadPlaylist(self.selectedPlayerId);
                });
        };

        self.addTrack = function() {
            audioplayerService.addTrack(self.selectedPlayerId, self.url, self.selectedFormat, self.trackIndex)
                .then((response) => {
                    if (response.error) {
                        return;
                    }
                    self.loadPlaylist(self.selectedPlayerId);
                });
        };

        self.removeTrack = function(trackIndex) {
            audioplayerService.removeTrack(self.selectedPlayerId, trackIndex)
                .then((response) => {
                    if (response.error) {
                        return;
                    }
                    self.loadPlaylist(self.selectedPlayerId);
                });
        };

        self.getDialogPlayer = function() {
            const players = self.audioplayerService.players || [];
            const byId = players.find((player) => player.playeruuid === self.selectedPlayerId);
            if (byId) {
                return byId;
            }
            if (self.playerIndex != null && players[self.playerIndex]) {
                return players[self.playerIndex];
            }
            return {};
        };

        self.loadPlaylist = function(playerId) {
            return audioplayerService.getPlaylist(playerId)
                .then((response) => {
                    self.selectedPlayerId = playerId;
                    self.repeat = response.data.repeat;
                    self.volume = response.data.volume;
                });
        };

        self.showPlaylist = function(item, index) {
            self.loadPlaylist(item.playerId).then(() => {
                self.playerIndex = index;
                self.openDialog();
            });
        };

        self.openDialog = function() {
            return $mdDialog.show({
                controller: function() { return self; },
                controllerAs: '$ctrl',
                templateUrl: 'player.dialog.html',
                parent: angular.element(document.body),
                clickOutsideToClose: false,
                fullscreen: true,
            });
        };

        self.cancelDialog = function() {
            $mdDialog.cancel();
        };

        $scope.$watchCollection(
            () => audioplayerService.playlist,
            (playlist) => {
                if (!Object.keys(audioplayerService.playlist).length) {
                    $mdDialog.cancel();
                }
            }
        );

        self.parsePlayers = function(rawPlayers) {
            self.players = [];
            for (const player of (rawPlayers || [])) {
                const track = player.track || {};
                const title = player.metadata?.title ?? track.resource ?? 'Unknown';
                const subtitle = player.metadata?.title
                    ? (player.metadata.artist || 'no artist') + ' - ' + (player.metadata.album || 'no album')
                    : (track.audio_format || '');

                self.players.push({
                    title,
                    subtitle,
                    playerId: player.playeruuid,
                    clicks: [
                        { tooltip: 'Toggle play/pause', icon: 'play-pause', click: self.pause },
                        { tooltip: 'Stop playback', icon: 'stop', click: self.stop },
                        { tooltip: 'Show player', icon: 'music-circle', click: self.showPlaylist },
                    ],
                });
            }
        };

        $scope.$watchCollection(
            () => audioplayerService.players,
            (players) => {
                self.parsePlayers(players);
            }
        );

        $scope.$watch(
            () => cleepService.modules['audioplayer'] && cleepService.modules['audioplayer'].config,
            (config) => {
                if (!config) {
                    return;
                }
                self.fadeInMs = config.fade_in_ms || 0;
                self.fadeOutMs = config.fade_out_ms || 0;
                self.crossfadeMs = config.crossfade_ms || 0;
            },
            true
        );
    };

    return {
        templateUrl: 'audioplayer.config.html',
        replace: true,
        scope: true,
        controller: audioplayerConfigController,
        controllerAs: '$ctrl',
    };
}]);
