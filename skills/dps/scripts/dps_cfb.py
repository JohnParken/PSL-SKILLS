# SPDX-License-Identifier: MIT
"""Strict in-memory MS-CFB subset, adapted from the tracked WPS allocation reader."""
import struct

SIGNATURE=bytes.fromhex('D0CF11E0A1B11AE1')
FREE=0xFFFFFFFF
END=0xFFFFFFFE
FAT_SECTOR=0xFFFFFFFD
DIFAT_SECTOR=0xFFFFFFFC
MAX_FILE_BYTES=32*1024*1024
MAX_STREAM_BYTES=MAX_FILE_BYTES
MAX_DIRECTORY_ENTRIES=4096
MAX_DEPTH=32
LEGACY_PPT_CLSID = bytes.fromhex("108d81649b4fcf1186ea00aa00b929e8")


class CompoundFile:
    """Read only an in-memory compound file whose allocation is fully validated."""

    def __init__(self, data, *, presentation=False):
        if not isinstance(data,bytes) or len(data)>MAX_FILE_BYTES:
            raise ValueError('CFB input exceeds 32 MiB or is not bytes')
        self.presentation = presentation
        self.physical_length = len(data)
        self.data=data
        self.used={}
        self.mini_used=set()
        self.paths={}
        self.streams={}
        self.quirks=[]
        if len(data)<512 or data[:8]!=SIGNATURE:
            raise ValueError('Missing/truncated CFB header')
        self.major=self.u16(26)
        shift=self.u16(30)
        if (self.major,shift) not in ((3,9),(4,12)) or self.u16(28)!=0xFFFE or self.u16(32)!=6:
            raise ValueError('Unsupported CFB version/sector shifts/byte order')
        self.sector_size=1<<shift
        self.sector_count=len(data)//self.sector_size-1
        self.header_clsid=data[8:24]
        if self.header_clsid!=bytes(16):
            if not (presentation and self.major == 3 and self.header_clsid == LEGACY_PPT_CLSID):
                raise ValueError('Nonzero CFB header CLSID')
        if data[34:40]!=bytes(6):
            if not presentation:
                raise ValueError('Nonzero reserved CFB header bytes')
            self.quirks.append('cfb_nonzero_reserved_header_bytes')
        if len(data)%self.sector_size:
            if not presentation:
                raise ValueError('CFB physical length is not sector aligned')
            self.quirks.append('cfb_trailing_unaligned_bytes')
        if self.sector_count<2:
            raise ValueError('CFB file lacks required header, FAT and directory sectors')
        if any(data[512:self.sector_size]):
            raise ValueError('Nonzero version-4 header padding')
        if self.u32(56)!=4096:
            raise ValueError('Unsupported mini-stream cutoff')
        directory_count=self.u32(40)
        fat_count=self.u32(44)
        difat_count=self.u32(72)
        if self.major==3 and directory_count or self.major==4 and not 1<=directory_count<=MAX_DIRECTORY_ENTRIES*128//self.sector_size:
            raise ValueError('Invalid/oversized directory sector count')
        if not 1<=fat_count<=512 or difat_count>16:
            raise ValueError('FAT/DIFAT count exceeds bounded reader limits')
        fat_ids=list(struct.unpack_from('<109I',data,76))
        difat_ids=[]
        current=self.u32(68)
        for _ in range(difat_count):
            self.claim(current,'DIFAT')
            difat_ids.append(current)
            values=struct.unpack('<'+'I'*(self.sector_size//4),self.sector(current))
            fat_ids.extend(values[:-1])
            current=values[-1]
        if current!=END:
            if difat_count or current!=FREE:
                raise ValueError('DIFAT count/termination mismatch or cycle')
            self.quirks.append('cfb_difat_start_marked_free')
        if len(fat_ids)<fat_count or any(value==FREE for value in fat_ids[:fat_count]) or any(value!=FREE for value in fat_ids[fat_count:]):
            raise ValueError('DIFAT FAT-location count/padding mismatch')
        fat_ids=fat_ids[:fat_count]
        for identifier in fat_ids:
            self.claim(identifier,'FAT')
        self.fat=[]
        for identifier in fat_ids:
            self.fat.extend(struct.unpack('<'+'I'*(self.sector_size//4),self.sector(identifier)))
        if len(self.fat)<self.sector_count:
            raise ValueError('FAT does not cover physical sectors')
        unbacked = next((self.sector_count + i
                         for i, value in enumerate(self.fat[self.sector_count:])
                         if value != FREE), None)
        if unbacked is not None:
            if not presentation:
                raise ValueError('FAT allocates sectors beyond physical input (first unbacked sector {})'.format(
                    unbacked))
            self.quirks.append('cfb_unbacked_fat_entries')
        if any(self.fat[identifier]!=DIFAT_SECTOR for identifier in difat_ids):
            raise ValueError('FAT/DIFAT sector type marker mismatch')
        fat_markers = {self.fat[identifier] for identifier in fat_ids}
        if fat_markers != {FAT_SECTOR}:
            if fat_markers - {FAT_SECTOR, END}:
                raise ValueError('FAT/DIFAT sector type marker mismatch')
            self.quirks.append('cfb_fat_sector_marked_end_of_chain')
        directory=self.regular(self.u32(48),None,'directory',MAX_DIRECTORY_ENTRIES*128)
        if self.major==4 and len(directory)!=directory_count*self.sector_size:
            raise ValueError('Directory declared size differs from chain')
        self.entries=[]
        for offset in range(0,len(directory),128):
            block=directory[offset:offset+128]
            kind=block[66]
            if kind==0:
                self.entries.append(None)
                continue
            if kind not in (1,2,5) or block[67] not in (0,1):
                raise ValueError('Unsupported directory entry type/color')
            length=struct.unpack_from('<H',block,64)[0]
            if offset == 0 and kind == 5 and presentation:
                valid_root = (
                    2 <= length <= 64 and length % 2 == 0 and block[length - 2:length] == bytes(2)
                )
                if valid_root:
                    try:
                        decoded_root = block[:length - 2].decode('utf-16le')
                    except UnicodeDecodeError:
                        decoded_root = ''
                else:
                    decoded_root = ''
                if decoded_root != 'Root Entry':
                    name = 'Root Entry'
                    self.quirks.append('cfb_nonstandard_root_entry_name')
                else:
                    name = decoded_root
            else:
                if not 2<=length<=64 or length%2 or block[length-2:length]!=bytes(2):
                    raise ValueError('Invalid directory name length/terminator')
                try:
                    name=block[:length-2].decode('utf-16le')
                except UnicodeDecodeError as exc:
                    raise ValueError('Malformed UTF-16 directory name') from exc
                if not name or any(char in name for char in ('\\','/',':','!','\0')):
                    raise ValueError('Unsafe/invalid CFB directory name')
            left,right,child=struct.unpack_from('<3I',block,68)
            start=struct.unpack_from('<I',block,116)[0]
            size=struct.unpack_from('<Q',block,120)[0]
            if size>MAX_FILE_BYTES or self.major==3 and size>>32:
                raise ValueError('Stream size exceeds reader limit')
            if kind==1 and (size or start):
                raise ValueError('Storage entry has nonzero stream fields')
            if kind==2 and child!=FREE:
                raise ValueError('Stream entry has child directory links')
            self.entries.append({'name':name,'kind':kind,'left':left,'right':right,'child':child,'start':start,'size':size})
        if not self.entries or self.entries[0] is None or self.entries[0]['kind']!=5 or self.entries[0]['name']!='Root Entry':
            raise ValueError('Directory root must be entry zero Root Entry')
        root=self.entries[0]
        if root['left']!=FREE or root['right']!=FREE or root['size']%64:
            raise ValueError('Invalid root siblings/mini-stream alignment')
        self.tree(root['child'])
        mini_count=self.u32(64)
        if mini_count>self.sector_count:
            raise ValueError('MiniFAT count exceeds physical input')
        mini_bytes=self.regular(self.u32(60),mini_count*self.sector_size,'mini FAT',MAX_FILE_BYTES)
        self.mini_fat=list(struct.unpack('<'+'I'*(len(mini_bytes)//4),mini_bytes)) if mini_bytes else []
        self.mini_stream=self.regular(root['start'],root['size'],'root mini stream',MAX_FILE_BYTES)
        total=0
        for path,entry in self.paths.items():
            if entry['kind']!=2:
                continue
            if entry['size'] > MAX_STREAM_BYTES:
                raise ValueError('User stream exceeds 32 MiB limit')
            total+=entry['size']
            if total>MAX_FILE_BYTES:
                raise ValueError('Aggregate stream size exceeds 32 MiB')
            content=self.mini(entry['start'],entry['size']) if 0<entry['size']<4096 else self.regular(entry['start'],entry['size'],'stream '+repr(path),MAX_STREAM_BYTES)
            self.streams[path]=content
        if any(value!=FREE and index not in self.used for index,value in enumerate(self.fat[:self.sector_count])):
            if not presentation:
                raise ValueError('Unreferenced allocated physical sector')
            self.quirks.append('cfb_unreferenced_sectors_skipped')
        if any(value!=FREE and index not in self.mini_used for index,value in enumerate(self.mini_fat)):
            if not presentation:
                raise ValueError('Unreferenced or out-of-range allocated mini sector')
            self.quirks.append('cfb_unreferenced_mini_sectors_skipped')
        self.encrypted=any(path[-1].casefold() in ('encryptioninfo','encryptedpackage') for path in self.paths)

    def u16(self,offset):
        return struct.unpack_from('<H',self.data,offset)[0]
    def u32(self,offset):
        return struct.unpack_from('<I',self.data,offset)[0]

    def sector(self,identifier):
        if type(identifier) is not int or not 0<=identifier<self.sector_count:
            raise ValueError('Sector pointer outside physical input')
        start=(identifier+1)*self.sector_size
        return self.data[start:start+self.sector_size]

    def claim(self,identifier,owner):
        self.sector(identifier)
        if ((identifier + 2) * self.sector_size > self.physical_length
                and not (owner.startswith('stream ') or owner == 'root mini stream')):
            raise ValueError('CFB allocation metadata is physically truncated')
        if identifier in self.used:
            raise ValueError('Sector chain cycle/cross-link/duplicate allocation')
        self.used[identifier]=owner

    def regular(self,start,size,owner,limit,*,materialize=True):
        if size is not None and size>limit:
            raise ValueError(owner+' exceeds byte budget')
        parts=[]
        current=start
        count=0
        expected=None if size is None else (size+self.sector_size-1)//self.sector_size
        while current!=END:
            if count>=limit//self.sector_size or expected is not None and count>=expected:
                raise ValueError(owner+' chain length/declared size exceeds limit')
            required = self.sector_size if size is None else min(self.sector_size, size - count * self.sector_size)
            if (current + 1) * self.sector_size + required > self.physical_length:
                raise ValueError(owner + ' declared content is physically truncated')
            self.claim(current,owner)
            if materialize:
                parts.append(self.sector(current))
            count+=1
            current=self.fat[current]
        if expected is not None and count!=expected:
            raise ValueError(owner+' chain is shorter than declared size')
        result=b''.join(parts)
        return result if size is None else result[:size]

    def mini(self,start,size):
        expected=(size+63)//64
        parts=[]
        current=start
        for _ in range(expected):
            if not 0<=current<len(self.mini_fat) or (current+1)*64>len(self.mini_stream):
                raise ValueError('Mini sector pointer outside mini stream/FAT')
            if current in self.mini_used:
                raise ValueError('Mini sector chain cycle/cross-link')
            self.mini_used.add(current)
            parts.append(self.mini_stream[current*64:(current+1)*64])
            current=self.mini_fat[current]
        if current!=END:
            raise ValueError('Mini chain length/termination differs from stream size')
        return b''.join(parts)[:size]

    def tree(self,child):
        visited={0}
        names={}
        stack=[(child,(),0)]
        while stack:
            identifier,parent,depth=stack.pop()
            if identifier==FREE:
                continue
            if depth>MAX_DEPTH:
                raise ValueError('Directory tree exceeds depth limit')
            if not 0<=identifier<len(self.entries) or identifier in visited or self.entries[identifier] is None:
                raise ValueError('Directory link cycle/shared/invalid entry')
            visited.add(identifier)
            entry=self.entries[identifier]
            if entry['kind']==5:
                raise ValueError('Multiple directory roots')
            key=(parent,entry['name'].casefold())
            if key in names:
                raise ValueError('Duplicate case-insensitive directory names')
            names[key]=identifier
            path=parent+(entry['name'],)
            self.paths[path]=entry
            stack.extend([(entry['right'],parent,depth+1),(entry['left'],parent,depth+1)])
            if entry['kind']==1:
                stack.append((entry['child'],path,depth+1))
        if any(entry is not None and index not in visited for index,entry in enumerate(self.entries)):
            if not self.presentation:
                raise ValueError('Unreachable nonempty directory entries')
            self.quirks.append('cfb_unreachable_directory_entries')
