from context_v9 import *
def faces():
    cv2.setNumThreads(4)
    front=cv2.CascadeClassifier(cv2.data.haarcascades+'haarcascade_frontalface_default.xml')
    profile=cv2.CascadeClassifier(cv2.data.haarcascades+'haarcascade_profileface.xml')
    feed=frames(first,stop,448,252)
    for l,r in zip(edges,edges[1:]):
        path=root/f'boxes-{l}.json'
        result={}
        for k,im in enumerate(itertools.islice(feed,r-l),l):
            if (k-l)%CFG['face_interval']!=CFG['face_interval']//2:continue
            gray=cv2.equalizeHist(cv2.cvtColor(im,cv2.COLOR_RGB2GRAY))
            boxes=list(front.detectMultiScale(gray,1.12,CFG['face_neighbors'],minSize=(25,25)))
            if not boxes:
                flip=(k-l)//CFG['face_interval']%2
                g=cv2.flip(gray,1) if flip else gray
                for x,y,w,h in profile.detectMultiScale(g,1.12,CFG['face_neighbors'],minSize=(30,30)):
                    boxes.append((448-x-w if flip else x,y,w,h))
            if boxes:result[k]=np.asarray(boxes).tolist()
        tmp=root/'boxes.tmp'
        tmp.write_text(json.dumps(result))
        tmp.replace(path)
        log(f'Frame {l} regions in {len(result)} samples')
