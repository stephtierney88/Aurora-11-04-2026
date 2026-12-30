"""Pure pose and user-priority owner shared by offline Aurora previews."""
from dataclasses import dataclass
import math

POSES=('idle','look_left','look_right','point_left','point_right','surprised','grin','curious','thinking','wink')


@dataclass
class AvatarPreviewState:
    """Volatile presentation state. User actions revoke older simulated AI intents."""
    visible: bool=False
    pose: str='idle'
    opacity: float=.78
    style: str='ghost'
    skin: str='ed'
    revision: int=0
    dragging: str | None=None
    closed: bool=False

    def _available(self):
        if self.closed:raise ValueError('Avatar preview is closed.')

    def show(self):
        self._available();self.visible=True;self.revision+=1

    def hide(self):
        self._available();self.visible=False;self.dragging=None;self.revision+=1

    def set_pose(self,pose):
        self._available()
        if pose not in POSES:raise ValueError('Choose a built-in idle, look, point or surprised pose.')
        self.pose=pose;self.revision+=1

    def set_opacity(self,value):
        self._available()
        if type(value) not in (int,float) or not math.isfinite(value) or not .45<=value<=1:
            raise ValueError('Opacity must be between 0.45 and 1.0.')
        self.opacity=float(value);self.revision+=1

    def set_style(self,value):
        self._available()
        if value not in ('panel','ghost'):raise ValueError('Choose panel or ghost style.')
        self.style=value;self.revision+=1

    def set_skin(self,value):
        self._available()
        if value not in ('basic','ed'):raise ValueError('Choose basic or ed skin.')
        self.skin=value;self.revision+=1

    def begin_drag(self,surface):
        self._available()
        if surface not in ('avatar','palette') or not self.visible:raise ValueError('Visible preview surface required.')
        self.dragging=surface;self.revision+=1

    def end_drag(self):
        self._available();self.dragging=None;self.revision+=1

    def simulated_pose(self,pose,*,expected_revision):
        """Preview the future ownership boundary; never called by a live model."""
        self._available()
        if type(expected_revision) is not int or expected_revision!=self.revision or self.dragging or not self.visible:
            return dict(applied=False,reason='user_control_or_stale_revision',revision=self.revision)
        self.set_pose(pose)
        return dict(applied=True,pose=self.pose,revision=self.revision,live_model=False)

    def close(self):
        self.visible=False;self.dragging=None;self.closed=True;self.revision+=1
