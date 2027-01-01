import type { ReactNode } from 'react'
import type { ServiceStatus } from '@/lib/types'
import { Status } from '../ui/status'
import {
  CodeFigure,
  DeployFigure,
  DiffFigure,
  LocationFigure,
  MappingFigure,
  ProductionMark,
  PsqlFigure,
  SelectedFigure,
  ServicesFigure,
  SharedTagFigure,
} from './figures'
import { STATUS, UI } from './names'
import { A, B, Bullets, C, Key, Minutes, Shell, Steps, Table } from './parts'

export interface HelpSection {
  /** The anchor. The app links to these, so they stay. */
  id: string
  title: string
  body: ReactNode
}

export interface HelpGroup {
  title: string
  sections: HelpSection[]
}

const label = (status: ServiceStatus) => <Status tone={STATUS[status].tone}>{STATUS[status].label}</Status>
const bad = (text: string) => (
  <Status key={text} tone="bad">
    {text}
  </Status>
)
const idle = (text: string) => (
  <Status key={text} tone="idle">
    {text}
  </Status>
)

// One example runs through the whole guide: a web shop in /opt/shop whose service `api` goes from v2.4.0 to v2.4.1.
export const GUIDE: HelpGroup[] = [
  {
    title: 'Start here',
    sections: [
      {
        id: 'getting-started',
        title: 'What this app does',
        body: (
          <>
            <p>
              Your programs run on servers. When a new version is ready, someone has to log in to the server, change a version
              number in a file and restart the program. Serverferry does that work for you, with buttons.
            </p>
            <p>
              It also shows what runs on the server, starts and stops <A to="containers">containers</A> and{' '}
              <A to="systemctl">systemctl services</A>, reads their <A to="logs">logs</A>, edits{' '}
              <A to="files">files</A>, updates <A to="git">git repositories</A>, inspects databases in the{' '}
              <B>Database</B> tab and opens a <A to="terminal">terminal</A>. The most common job is putting a new version online, so that comes first.
            </p>
            <p>
              Say your web shop has a part called <C>api</C>. It runs version v2.4.0, and v2.4.1 has just been released. This
              is what you did until now, and what you do here:
            </p>
            <Table
              heads={['By hand', 'In this app']}
              widths={['50%', '50%']}
              rows={[
                [<C key="c">ssh deploy@10.20.0.14</C>, <>Choose the server, type your password, press {UI.connect}.</>],
                [<C key="c">sudo su</C>, 'Done for you.'],
                [<C key="c">cd /opt/shop</C>, 'Done for you. The page shows which folder you are in.'],
                [
                  <>
                    Open <C>.env</C>, change <C>API_TAG=v2.4.0</C> to <C>v2.4.1</C>
                  </>,
                  <>
                    Press <B>{UI.changeTag}</B> next to Api and pick v2.4.1 from the list.
                  </>,
                ],
                [
                  <C key="c">docker compose pull api</C>,
                  <>
                    Press <B>{UI.deploy}</B>. This one button does the pull, the restart and the check.
                  </>,
                ],
                [<C key="c">docker compose up -d api</C>, 'Done for you.'],
                [
                  <>
                    Run <C>docker ps</C> and hope it stays up
                  </>,
                  'The app watches the new version and tells you if it does not stay up.',
                ],
              ]}
            />
            <h3>What you need</h3>
            <Bullets>
              <li>The user name, and the password or SSH key, you already use to log in to the server.</li>
              <li>Your VPN, if you normally need it.</li>
              <li>
                Permission to run <C>sudo su</C> there.
              </li>
            </Bullets>
          </>
        ),
      },
      {
        id: 'words',
        title: 'The words, in plain English',
        body: (
          <>
            <p>These words are on nearly every page. If you know them already, skip this.</p>
            <Table
              heads={['Word', 'What it is', 'In the web shop']}
              widths={['17%', '49%', '34%']}
              rows={[
                ['Server', 'A computer somewhere else that runs your programs.', '10.20.0.14, called prod-1'],
                ['Service', 'One part of your application.', 'api, web, worker and the database'],
                [
                  'Image',
                  'A program packed in a box, ready to run. A new version is a new box.',
                  <C key="c">shop/api</C>,
                ],
                [
                  'Systemctl service',
                  'A program the server starts by itself, without a container.',
                  <C key="c">shop-mailer</C>,
                ],
                ['Tag', 'The label on the box: which version is inside.', 'v2.4.0'],
                ['Container', 'The box, opened and running.', 'The api that answers customers right now'],
                [
                  'Registry',
                  'The warehouse where all boxes are kept. Docker Hub is one; many companies have their own.',
                  <C key="c">registry.example.com</C>,
                ],
                ['Pull', 'Fetching a box from the warehouse to the server.', 'Fetching api v2.4.1'],
                [
                  'Compose file',
                  'The list of all services and the box each one uses. A file named docker-compose.yml.',
                  <C key="c">/opt/shop/docker-compose.yml</C>,
                ],
                [
                  '.env file',
                  'A small file with settings, one per line. The versions are written here.',
                  <C key="c">API_TAG=v2.4.0</C>,
                ],
                ['Deploy', 'Switching a service to the version that .env says.', 'api goes from v2.4.0 to v2.4.1'],
                ['Root', 'The user who may do everything on a server. You become root with sudo su.', 'The app works as root'],
              ]}
            />
          </>
        ),
      },
      {
        id: 'first-deploy',
        title: 'Your first deploy, step by step',
        body: (
          <>
            <p>You want the shop’s api on v2.4.1.</p>
            <Steps>
              <li>
                <B>Connect.</B> Choose the server from the list, or type its address. Type your password (<B>Show</B> in the
                field lets you check it) and your own name, then press <B>{UI.connect}</B>. No password, but a key file? <A to="keys">Use an SSH key</A>. Your teammates see your name while you deploy.
              </li>
              <li>
                <B>First time on this server?</B> The app shows a long code called a fingerprint and asks whether to trust it.
                Compare it if you can, then press <B>{UI.trust}</B>. <A to="security">What is that?</A>
              </li>
              <li>
                <B>Asked for a code?</B> Type the one from your phone. <A to="codes">About codes</A>
              </li>
              <li>
                <B>Look at the line above the list.</B> It says which server and folder you are in. Wrong one?{' '}
                <A to="location">Change it</A>
              </li>
              <li>
                <B>Find Api and press {UI.changeTag}.</B> Pick v2.4.1. The app shows the one line that will change.
              </li>
              <li>
                <B>Press {UI.deploy}.</B> The bar at the bottom shows how far it is, and says so when the new version is running.
              </li>
              <li>
                <B>Press {UI.disconnect}</B> when you are done.
              </li>
            </Steps>
            <ServicesFigure />
            <p>
              <B>Something looks wrong afterwards?</B> Press <B>{UI.rollBack}</B> in the bar at the bottom, and the shop goes back
              to v2.4.0.
            </p>
            <p>
              A server marked <ProductionMark /> is the real one that customers use. The mark is on every page and in every
              question, so you cannot mistake it for a test server.
            </p>
          </>
        ),
      },
      {
        id: 'keys',
        title: 'Log in with an SSH key',
        body: (
          <>
            <p>
              Some servers do not let anyone in with a password. They want a key: a small file on your computer that proves who you
              are. Many cloud servers work this way.
            </p>
            <Steps>
              <li>
                On the connect page, choose <B>{UI.sshKey}</B> under <em>Log in with</em>.
              </li>
              <li>
                Press <B>{UI.chooseFile}</B> and pick your private key, or paste its text. It is usually in the folder{' '}
                <C>.ssh</C> in your home folder, with a name like <C>id_ed25519</C> or <C>id_rsa</C>, or it ends in <C>.pem</C>.
              </li>
              <li>
                <B>A field for a passphrase appears?</B> Your key is protected with one. Type it.
              </li>
              <li>
                <B>Password for sudo:</B> the password that <C>sudo su</C> asks for on this server. Leave it empty if there is
                none, as on most cloud servers. If it is needed after all, the app asks you. It is never used to log in.
              </li>
              <li>
                Press <B>{UI.connect}</B>.
              </li>
            </Steps>
            <p>
              Example: you normally type <C>ssh -i shop.pem ubuntu@10.20.0.14</C>. Then the server is 10.20.0.14, the user name is
              ubuntu, and the key is the file shop.pem.
            </p>
            <h3>Good to know</h3>
            <Bullets>
              <li>
                A key has two halves, two files with the same name. The app needs the private one. The one that ends in{' '}
                <C>.pub</C> is the public half, which belongs on the server.
              </li>
              <li>The app uses the key once, to log in, and then forgets it. Next time you choose the file again.</li>
              <li>
                <B>A key from PuTTY (.ppk)?</B> Open it in PuTTYgen, choose Conversions, then Export OpenSSH key. Use the new file.
              </li>
              <li>If the server wants a password or a code as well as the key, the app asks you for it.</li>
              <li>Keys on a USB security key do not work here, because the app runs on another computer.</li>
            </Bullets>
          </>
        ),
      },
      {
        id: 'codes',
        title: 'Verification codes',
        body: (
          <>
            <p>
              Some servers want a code as well as your password, like a bank does. It is the same code you use when you log in to
              that server without this app, for example from the authenticator app on your phone.
            </p>
            <CodeFigure />
            <Bullets>
              <li>You have 60 seconds. If you miss it, connect again.</li>
              <li>If the code on your phone is about to change, wait for the next one.</li>
              <li>492 118 and 492118 are the same. Spaces do not matter.</li>
              <li>The app does not make these codes. If you have none, ask whoever manages the server.</li>
              <li>
                Most codes work only once. If a server asks for one when you log in and again after <C>sudo su</C>, wait for the
                next code before you answer the second time.
              </li>
            </Bullets>
            <h3>What servers ask, and what you do</h3>
            <Table
              heads={['The server wants', 'What you do']}
              widths={['46%', '54%']}
              rows={[
                ['Password and code, in any order', 'Type the password in the form. The app asks you for the code.'],
                [
                  <>
                    A code after <C key="c">sudo su</C> as well
                  </>,
                  'The app asks you once, while it connects. After that everything runs as root without asking again, also deploys and terminals.',
                ],
                [
                  'Password and code in one go, like password492118',
                  'Leave the password empty in the form. The app then shows each question of the server, and you type the answer yourself.',
                ],
                [
                  <>
                    Another password for <C key="c">sudo su</C>
                  </>,
                  'The same: leave the password empty and answer each question.',
                ],
                [
                  <>
                    The password of root for <C key="c">sudo su</C>, as SUSE does
                  </>,
                  'Type your own password in the form. The app sees that the server wants another one and asks you for the password of root.',
                ],
              ]}
            />
          </>
        ),
      },
      {
        id: 'location',
        title: 'Folder, compose file, .env and project name',
        body: (
          <>
            <p>
              By hand you type <C>cd /opt/shop</C> before you do anything. The app does the same after it logs in, and shows
              where it is in the line above the services:
            </p>
            <LocationFigure />
            <p>
              Read it from left to right: this server, this folder, this compose file with this .env file, and the project name. Click a
              part to copy it.
            </p>
            <h3>How does it know the folder?</h3>
            <Bullets>
              <li>An administrator has set it for this server. Then it opens by itself.</li>
              <li>
                Otherwise the app asks Docker which projects run there. If there is only one, it opens that. If there are several,
                you choose.
              </li>
            </Bullets>
            <h3>Go to another folder</h3>
            <Steps>
              <li>
                Press <B>{UI.change}</B> in that line.
              </li>
              <li>
                Pick a project, or type the folder, for example <C>/opt/shop</C>. It is the one with docker-compose.yml in it.
              </li>
              <li>
                Is the .env file somewhere else? Type where, for example <C>/etc/shop/production.env</C>. If it is in the same
                folder, leave this empty.
              </li>
              <li>
                Press <B>{UI.openFolder}</B>.
              </li>
            </Steps>
            <p>This changes it only for you. To change it for everyone, ask an administrator.</p>
            <h3>Which compose file?</h3>
            <p>
              The app uses docker-compose.yml. Is your file called something else, like docker-compose.prod.yml? Press{' '}
              <B>{UI.change}</B>. The compose files of the folder are listed, so you only click the right one. The services, tags and
              mappings then come from that file.
            </p>
            <p>
              The last part of the line is the <A to="project-name">project name</A>.
            </p>
          </>
        ),
      },
      {
        id: 'project-name',
        title: 'The project name',
        body: (
          <>
            <p>
              Docker puts a name on every container it starts, so it knows which ones belong together. By hand it is the part
              after <C>-p</C>:
            </p>
            <Shell>{'docker compose -p shop up -d'}</Shell>
            <p>
              The app uses one name for everything it does with a project: deploy, start, stop, logs, roll back and take down. The
              line above the services shows it and says where it came from, for example <B>shop, from the folder name</B>.
            </p>
            <h3>The three choices</h3>
            <p>
              You see them when you open a folder, or when you press <B>{UI.change}</B> above the services.
            </p>
            <Table
              heads={['Choice', 'What it does']}
              widths={['36%', '64%']}
              rows={[
                [<B key="a">{UI.nameAutomatic}</B>, 'The app finds the right name. Keep this if you are not sure.'],
                [<B key="b">{UI.nameTyped}</B>, 'You type the name, as you would after -p.'],
                [
                  <B key="c">{UI.nameNone}</B>,
                  'The same as docker compose without -p: the name in the compose file or .env, otherwise the name of the folder.',
                ],
              ]}
            />
            <h3>How the automatic choice works</h3>
            <p>It takes the first of these that exists:</p>
            <Steps>
              <li>The name the containers of this folder already have.</li>
              <li>
                The name written down in the folder: <C>COMPOSE_PROJECT_NAME</C> in .env, or else <C>name:</C> in the compose file.
              </li>
              <li>
                A default from an administrator, first the one for this server, then the one for all servers. It is skipped if
                another folder on the server already uses that name.
              </li>
              <li>
                The name of the folder. For <C>/opt/shop</C> that is <C>shop</C>.
              </li>
            </Steps>
            <h3>Why the name matters</h3>
            <p>
              Say <C>/opt/webshop</C> already runs under the name <C>shop</C>. If you open it with <B>{UI.nameNone}</B>, it is
              called <C>webshop</C>, like the folder. For Docker that is a different project. A deploy would not replace your
              containers. It would start a second copy next to them, with an empty database.
            </p>
            <p>
              The app warns you before that happens and offers <B>Use shop</B>. It deploys under the other name only after you tick
              a box to say that you want a second copy.
            </p>
          </>
        ),
      },
      {
        id: 'mapping',
        title: 'Mapping: how a tag finds its image',
        body: (
          <>
            <p>
              <C>API_TAG=v2.4.1</C> is only a version number. Version 2.4.1 of what? Connecting a number to an image is called
              mapping. Your compose file already does it, and the app reads it from there:
            </p>
            <MappingFigure />
            <p>So nobody has to type the name of a repository into this app. It learns three things from that one line:</p>
            <Table
              heads={['Part of the line', 'What the app learns']}
              widths={['40%', '60%']}
              rows={[
                [
                  <C key="c">registry.example.com</C>,
                  'Which warehouse to ask. If the line has no such part, as in shop/api, it is Docker Hub.',
                ],
                [
                  <C key="c">shop/api</C>,
                  'Which image to list the versions of. On Docker Hub the first word, shop, is the account name.',
                ],
                [<C key="c">{'${API_TAG}'}</C>, 'Which line of .env to change when you pick another version.'],
              ]}
            />
            <h3>And the user name and password for the registry?</h3>
            <p>
              The app never asks for them. Someone once ran <C>docker login</C> on that server, and Docker remembers it there. The
              app lets the server ask the registry, so it sees exactly what the server may see. If nobody has logged in yet, the
              service says “{STATUS.login_required.label}”. <A to="registry-login">Log in once</A>
            </p>
            <h3>See the mapping of a service</h3>
            <p>
              Press <B>{UI.changeTag}</B> or <B>{UI.details}</B>, then open <B>Mapping</B>. You see the line from the compose file,
              the variable and the registry. “From the compose file” means the app found it by itself.
            </p>
            <h3>Use your own, and go back</h3>
            <p>
              Sometimes you want the list of versions from another place. Example: your company copies all images from{' '}
              <C>registry.example.com/shop/api</C> to <C>mirror.example.com/shop/api</C>, and you want to look in the copy.
            </p>
            <Steps>
              <li>
                Open <B>Mapping</B> and press <B>Use my own</B>.
              </li>
              <li>
                Type <C>mirror.example.com/shop/api</C>, without a version, and press <B>Save mapping</B>. It counts for everyone
                who works on this project.
              </li>
              <li>
                Changed your mind? Press <B>Use the compose file again</B>. Your own mapping is deleted, and what the compose file
                says counts again.
              </li>
            </Steps>
            <p>
              <B>Your own mapping only changes where the app looks for versions.</B> Docker still fetches the image that the
              compose file names. If you want to run a different image, change the compose file.
            </p>
            <h3>If a tag cannot be changed here</h3>
            <Table
              heads={['The line in the compose file', 'What it means']}
              widths={['46%', '54%']}
              rows={[
                [<C key="c">{'image: shop/api:${API_TAG}'}</C>, 'Good. The version comes from .env, and you can change it here.'],
                [
                  <C key="c">image: postgres:17</C>,
                  'The version is written in the line itself, so there is nothing in .env to change. Often on purpose, for example for a database.',
                ],
                [
                  <C key="c">build: ./api</C>,
                  <>
                    The image is made on the server from source code. There are no versions to pick, only <B>{UI.rebuild}</B>.
                  </>,
                ],
              ]}
            />
            <p>
              The opposite also happens: .env has <C>OLD_TAG=v1</C>, but no image line uses it. Changing it would change no
              container. The app lists such lines below the services, so you know.
            </p>
          </>
        ),
      },
      {
        id: 'statuses',
        title: 'What the statuses mean',
        body: (
          <>
            <p>
              Every service has a status. Green is fine, amber means there is something to do, red means something is wrong, grey
              is only information. Services that need you are at the top.
            </p>
            <Table
              heads={['Status', 'In plain words', 'What to do']}
              widths={['25%', '40%', '35%']}
              rows={[
                [label('up_to_date'), 'The right version is running, and there is no newer one with the same tag.', 'Nothing.'],
                [
                  label('saved_not_deployed'),
                  '.env says v2.4.1, but v2.4.0 is still running. Someone saved the tag and has not deployed yet.',
                  <>
                    Press <B>{UI.deploy}</B>.
                  </>,
                ],
                [
                  label('update_available'),
                  'You use a tag that moves, like latest, and someone has put a newer image under it.',
                  <>
                    Press <B>{UI.pullLatest}</B>.
                  </>,
                ],
                [
                  label('restart_needed'),
                  'The new image is already on the server, but the old one is still running.',
                  <>
                    Press <B>{UI.deploy}</B>.
                  </>,
                ],
                [
                  label('not_pulled'),
                  'The image has not been fetched to this server yet.',
                  <>
                    Press <B>{UI.deploy}</B>. It fetches it.
                  </>,
                ],
                [
                  label('tag_missing'),
                  '.env has a version that does not exist in the registry. Often a typing mistake.',
                  'Pick another tag, or wait until that version has been built.',
                ],
                [
                  label('login_required'),
                  'The server may not look into this registry yet.',
                  <A key="a" to="registry-login">
                    Log in once on that server
                  </A>,
                ],
                [
                  label('registry_unreachable'),
                  'The server could not reach the registry. Your service may be running fine.',
                  <>
                    Press <B>{UI.checkAgain}</B> in a minute.
                  </>,
                ],
                [
                  label('not_running'),
                  'It should run, but it does not, and nobody stopped it.',
                  <>
                    Read its <A to="logs">logs</A>, then press <B>{UI.deploy}</B>.
                  </>,
                ],
                [
                  label('stopped'),
                  'Someone switched it off on purpose.',
                  <>
                    Press <B>{UI.start}</B> when you need it again.
                  </>,
                ],
                [
                  label('finished'),
                  'It ended without an error and is not running now. Normal for a job that runs once, such as preparing a database.',
                  <>
                    If it should run all the time, press <B>{UI.start}</B>.
                  </>,
                ],
                [
                  bad('Unhealthy'),
                  'It runs, but its own health test fails.',
                  <>
                    Read its <A to="logs">logs</A>. Did it start with a deploy? <A to="rollback">Roll back</A>.
                  </>,
                ],
                [
                  bad('Keeps restarting'),
                  'It crashes, starts, and crashes again.',
                  <>
                    The last lines of its <A to="logs">logs</A> usually say why, for example a missing setting.
                  </>,
                ],
                [
                  bad('Exited'),
                  'It stopped by itself.',
                  <>
                    Read its <A to="logs">logs</A>, then press <B>{UI.deploy}</B>.
                  </>,
                ],
                [
                  label('built_locally'),
                  'It is made on the server from source code, so there is no version to pick.',
                  <>
                    <B>{UI.rebuild}</B> makes it again from the code that is there now.
                  </>,
                ],
                [
                  label('unknown'),
                  'The app could not find out.',
                  <>
                    Press <B>{UI.checkAgain}</B>, or look under {UI.containers}.
                  </>,
                ],
                [idle('Checking'), 'The app is asking the registry right now.', 'Wait a few seconds.'],
                [
                  idle('Picked, not saved'),
                  'You picked a tag, but nothing has been written yet. Only you see this.',
                  <>
                    <B>{UI.deploy}</B>, <B>{UI.saveTag}</B> or <B>{UI.undo}</B>.
                  </>,
                ],
              ]}
            />
          </>
        ),
      },
    ],
  },
  {
    title: 'Change and deploy',
    sections: [
      {
        id: 'save-vs-deploy',
        title: 'Save a tag or deploy it',
        body: (
          <>
            <p>After you pick a tag there are two buttons. The difference matters:</p>
            <Bullets>
              <li>
                <B>{UI.saveTag}</B> only writes the new version into .env. Customers notice nothing.
              </li>
              <li>
                <B>{UI.deploy}</B> writes it <em>and</em> switches the service to it now.
              </li>
            </Bullets>
            <p>
              Example: you prepare tonight’s release in the afternoon with <B>{UI.saveTag}</B>. At 10 pm you press{' '}
              <B>{UI.deploy}</B>, and it goes live.
            </p>
            <DiffFigure />
            <h3>All the buttons</h3>
            <Table
              heads={['Button', 'What happens', 'Use it when']}
              widths={['20%', '43%', '37%']}
              rows={[
                [UI.saveTag, 'Writes .env. Nothing restarts.', 'You want to prepare a change.'],
                [UI.deploy, 'Writes .env if you picked a tag, fetches the image, restarts this service.', 'You want a version live now.'],
                [UI.pullLatest, 'Fetches the newest image of the same tag and restarts this service.', 'You use a tag like latest or main.'],
                [UI.deploySelected, 'The same as Deploy, for every service you ticked.', 'Several services belong to one release.'],
                [
                  UI.deployAll,
                  'Fetches everything and restarts only what changed. Also starts services that were stopped.',
                  'You want the whole project to match .env.',
                ],
              ]}
            />
            <h3>Is my .env file safe?</h3>
            <Bullets>
              <li>Only the version changes. Passwords, comments and all other lines stay exactly as they are.</li>
              <li>A copy of the old file is made first. You can bring it back under {UI.history}.</li>
              <li>If someone else changed the file a moment ago, nothing is written, and you get to see the new state first.</li>
            </Bullets>
            <h3>Two services change together?</h3>
            <p>
              Some services share one line in .env. In the shop, <C>worker</C> and <C>scheduler</C> both use <C>WORKER_TAG</C>.
              The table then shows the tag once, in a row that says “Shared tag”, with both services under it.
              Change the tag there, and both change. Restart, stop and logs still work for each service alone, from its own
              row.
            </p>
            <SharedTagFigure />
          </>
        ),
      },
      {
        id: 'deploy',
        title: 'What a deploy does',
        body: (
          <>
            <p>Four steps, one after the other. If one goes wrong, the rest does not happen.</p>
            <Table
              heads={['Step', 'What happens', 'If it goes wrong']}
              widths={['16%', '44%', '40%']}
              rows={[
                ['Save tag', 'Checks that the version exists, then writes it into .env.', 'Nothing has changed.'],
                [
                  'Pull',
                  'Fetches the new image. The old version keeps running meanwhile.',
                  'The old version is put back in .env and keeps running. Customers notice nothing.',
                ],
                [
                  'Start',
                  'Replaces the old container with the new one. The service is away for a moment.',
                  <>
                    The new tag stays in .env, so you can look at the problem. Press <B>{UI.rollBack}</B> to go back.
                  </>,
                ],
                [
                  'Health check',
                  'Watches the new version for up to 90 seconds: does it stay up, and does its health test pass?',
                  <>
                    You see what went wrong, with the last log lines. Press <B>{UI.rollBack}</B> to go back.
                  </>,
                ],
              ]}
            />
            <DeployFigure />
            <h3>Questions people ask</h3>
            <Bullets>
              <li>
                <B>Can I close the browser?</B> Yes. The deploy runs on the server and finishes without you, even if your VPN
                drops.
              </li>
              <li>
                <B>What if two people deploy at once?</B> Only one deploy at a time can run on a server. The other person sees who
                is busy and follows it live.
              </li>
              <li>
                <B>Can I stop it?</B> Yes, with <B>Cancel</B> in the bar, until the health check begins. Before the start step,
                everything stays as it was.
              </li>
              <li>
                <B>Does “deployed” mean it works?</B> It means that the right image is running, and that its health test passed if
                it has one. A service without a health test is watched for only a few seconds. If it crashes a minute later, the
                deploy still says it worked, but the status turns red. So look at the list once more before you leave.
              </li>
            </Bullets>
          </>
        ),
      },
      {
        id: 'deploy-all',
        title: 'Deploy several services, or all',
        body: (
          <>
            <h3>Several</h3>
            <p>Example: api and web belong to the same release.</p>
            <Steps>
              <li>
                Press <B>{UI.changeTag}</B> next to Api and pick v2.4.1. Do the same for Web.
              </li>
              <li>
                A bar appears at the bottom. Press <B>{UI.deploySelected}</B>.
              </li>
              <li>Check the list of changes and confirm. Both go live in one go.</li>
            </Steps>
            <SelectedFigure />
            <p>You can take your time: what you picked is remembered in your browser until you deploy or discard it.</p>
            <h3>All</h3>
            <p>
              <B>{UI.deployAll}</B> brings every service in line with .env. Services that did not change keep running without a
              break.
            </p>
            <Bullets>
              <li>
                <B>Services someone switched off are started again.</B> The app names them before you confirm. To keep them off,
                tick the others and use <B>{UI.deploySelected}</B>.
              </li>
              <li>
                <B>{UI.recreate}</B> also replaces what did not change. Everything is away for a moment, so tick it only if you
                have a reason.
              </li>
            </Bullets>
          </>
        ),
      },
      {
        id: 'rollback',
        title: 'Roll back',
        body: (
          <>
            <p>
              Rolling back means: put the old version back. Example: v2.4.1 is live, and customers cannot pay any more. You go
              back to v2.4.0 first and look for the mistake afterwards.
            </p>
            <Steps>
              <li>
                Just deployed? Press <B>{UI.rollBack}</B> in the bar at the bottom. Otherwise open <B>{UI.history}</B> and find the
                deploy.
              </li>
              <li>Check the versions it goes back to, and confirm.</li>
            </Steps>
            <Bullets>
              <li>Only what that deploy changed goes back. Other services are left alone.</li>
              <li>
                <B>The database does not go back.</B> If the new version changed it, ask the developers before you roll back.
              </li>
              <li>
                After <B>{UI.pullLatest}</B> there is nothing to go back to, because the tag is still called latest. Pick an older
                tag instead. This is a good reason to use real version numbers.
              </li>
            </Bullets>
          </>
        ),
      },
      {
        id: 'stop-services',
        title: 'Stop, start and restart services',
        body: (
          <>
            <p>
              For one service, open the menu with the three dots at the end of its row. For several, tick their boxes. A
              bar with <B>{UI.start}</B>, <B>{UI.restart}</B> and <B>{UI.stop}</B> appears at the bottom. The box at the top of the
              table ticks all of them.
            </p>
            <p>
              Example: you tick api, web and worker, and worker is already off. The bar shows <B>{UI.start} 1</B>,{' '}
              <B>{UI.restart} 2</B> and <B>{UI.stop} 2</B>: only what runs can be stopped.
            </p>
            <Table
              heads={['Button', 'What happens', 'Good to know']}
              widths={['16%', '42%', '42%']}
              rows={[
                [
                  UI.stop,
                  'Switches the service off. Its data stays.',
                  'Services that need it may fail meanwhile. In the shop, api cannot work without the database.',
                ],
                [UI.start, 'Switches it on again, with the version it had.', 'It does not fetch a newer version. Deploy does that.'],
                [
                  UI.restart,
                  'Off and on again, for example when it hangs.',
                  'It does not use a new tag or a changed .env. Deploy does that.',
                ],
              ]}
            />
            <h3>Take down everything</h3>
            <p>
              <B>{UI.takeDownAll}</B>, next to <B>{UI.deployAll}</B>, is <C>docker compose down</C>: it stops and also removes every
              container of the open project. You type the project name first, so it cannot happen by accident. Data and .env stay,
              and <B>{UI.deployAll}</B> brings everything back.
            </p>
          </>
        ),
      },
    ],
  },
  {
    title: 'Look inside',
    sections: [
      {
        id: 'containers',
        title: 'Containers',
        body: (
          <>
            <p>
              <B>{UI.services}</B> shows your project. <B>{UI.containers}</B> shows everything that runs on the server, also what
              belongs to other projects. Use it to look at logs or to restart a single container.
            </p>
            <Bullets>
              <li>
                The short code under each name, like <C>3f9a1c07be42</C>, is the container id. Click it to copy the full id, for
                example to use it in the terminal. A new deploy makes a new container, so the id changes.
              </li>
              <li>“Exited (0)” ended without an error, like a job that is done. Any other number means it ended with one.</li>
              <li>
                <B>Take down</B> removes all containers of a project’s compose file, so all its services are offline. You have to type its name
                first, so it cannot happen by accident. Data and .env stay, and <B>{UI.deployAll}</B> brings it back.
              </li>
            </Bullets>
          </>
        ),
      },
      {
        id: 'systemctl',
        title: 'Systemctl services',
        body: (
          <>
            <p>
              Not everything on a server runs in a container. Some programs are started by the server itself. Those are called
              systemctl services, or systemd services. The <B>{UI.systemctl}</B> tab finds all of them by itself. You do not have
              to set anything up.
            </p>
            <p>
              Example: the shop has a small program <C>shop-mailer</C> that sends the order emails, and it is not in a container.
              No emails arrive. You open <B>{UI.systemctl}</B>, see “Failed, exit code 1” next to it, press <B>{UI.logs}</B> to
              read why, and press <B>{UI.start}</B> when it is solved.
            </p>
            <h3>The three groups</h3>
            <Bullets>
              <li>
                <B>Need attention</B>: services that failed, or that end and start again all the time.
              </li>
              <li>
                <B>Your services</B>: the ones somebody added to this server. Their file is in <C>/etc/systemd/system</C>.
              </li>
              <li>
                <B>From the operating system</B>: everything that came with the server or a package, such as cron or nginx. It is
                closed at first. The filter looks through it too.
              </li>
            </Bullets>
            <h3>What the words mean</h3>
            <Table
              heads={['You see', 'It means']}
              widths={['36%', '64%']}
              rows={[
                [<Status key="s" tone="ok">Running for 4 days</Status>, 'All is well.'],
                [bad('Failed, exit code 1'), 'It ended with an error and stays off. Look at its logs.'],
                [bad('Keeps restarting, exit code 1'), 'It ends with an error again and again, and the server starts it each time.'],
                [idle('Stopped'), 'It is off. Somebody stopped it, or nobody started it.'],
                [idle('Waits for its timer'), 'It is off now and runs at set times, for example every night.'],
                [idle('Starts when needed'), 'It is off until somebody connects to it. ssh often works this way.'],
                [idle('Finished 3 h ago'), 'A job that ran and is done.'],
              ]}
            />
            <h3>What you can do</h3>
            <Table
              heads={['Button', 'What happens']}
              widths={['30%', '70%']}
              rows={[
                [UI.start, 'Starts it, then watches it for a few seconds. If it ends again, you see its last log lines.'],
                [UI.stop, 'Switches it off. If other services need it, the window names them first, because they stop too.'],
                [UI.restart, 'Off and on again.'],
                ['Reload settings', 'It reads its settings again without stopping. Only some programs can do this.'],
                [
                  'Start on boot',
                  'Whether it starts by itself after the server was restarted. This does not start or stop it now.',
                ],
                ['Service file', 'Shows how the server starts it. You can read it here, not change it.'],
              ]}
            />
            <p>
              For several at once, tick their boxes. A bar with <B>{UI.start}</B>, <B>{UI.restart}</B> and <B>{UI.stop}</B> appears
              at the bottom.
            </p>
            <h3>Services you cannot stop here</h3>
            <p>
              Without ssh, the network, the firewall or the login services nobody could reach the server any more, not even to
              repair it. So the app does not stop them. ssh and Docker can be restarted. Restarting Docker stops every container
              for a while, and is not possible during a deploy.
            </p>
            <Bullets>
              <li>
                <B>The log is nearly empty?</B> Many programs write their log to a file, for example in <C>/var/log/nginx</C>. Read
                it in the <B>{UI.terminal}</B> tab.
              </li>
              <li>
                <B>Passwords in a service file</B> are shown as dots. A password written in an unusual way could still be visible,
                so look before you send the file to somebody.
              </li>
              <li>
                <B>“Its service file was changed”</B>: somebody edited it, but the server still uses the old one until someone runs{' '}
                <C>systemctl daemon-reload</C> as root.
              </li>
            </Bullets>
          </>
        ),
      },
      {
        id: 'logs',
        title: 'Logs',
        body: (
          <>
            <p>
              A log is the diary of a program: what it did and what went wrong. If something does not work, look here first.
              Press <B>{UI.logs}</B> in the menu of a service, or in the <B>{UI.containers}</B> or <B>{UI.systemctl}</B> tab.
            </p>
            <h3>What do you want to know?</h3>
            <Table
              heads={['You want to', 'Do this']}
              widths={['42%', '58%']}
              rows={[
                ['See what just happened', 'Nothing to choose. The last lines are shown first.'],
                ['Watch while you try something', 'Leave Follow live on. New lines appear by themselves.'],
                ['See how it started', 'Choose First lines.'],
                ['Look further back', 'Choose a larger number of lines, up to 10,000.'],
                [
                  'Find an error',
                  <>
                    Type <C>error</C> into the search field. It looks through the lines on the screen.
                  </>,
                ],
                [
                  'Find something older',
                  <>
                    Press <B>{UI.searchLog}</B>. The server then searches everything it has kept.
                  </>,
                ],
                ['Know when it happened', 'Turn on Timestamps. The times are in UTC, not in your local time.'],
                [
                  'Send it to a colleague',
                  <>
                    <B>{UI.export}</B> saves it as a text file: the lines shown, only the matches, or everything up to 100 MB.
                  </>,
                ],
              ]}
            />
            <Bullets>
              <li>
                <B>A deploy deletes the old log</B> when it replaces the container. Export it first if you still need it.
              </li>
              <li>Logs can contain names, addresses or keys. Think before you send one to somebody.</li>
            </Bullets>
          </>
        ),
      },
      {
        id: 'container-shell',
        title: 'A shell inside a container',
        body: (
          <>
            <p>
              A shell is a window where you type commands. <B>{UI.openShell}</B> opens one <em>inside</em> a container, as if you
              stepped into the box. Example: you want to know whether a file really made it into the new version.
            </p>
            <Steps>
              <li>
                Choose <B>{UI.openShell}</B> in the menu of the service. It has to be running.
              </li>
              <li>
                Type a command, for example <C>ls</C> to list the files.
              </li>
              <li>
                Type <C>exit</C> when you are done. The service keeps running.
              </li>
            </Steps>
            <Bullets>
              <li>What you change in here is lost when a deploy replaces the container. Use it to look, not to repair.</li>
              <li>
                Your .env and compose file are not in here. They are on the server: use the <A to="terminal">server terminal</A>.
              </li>
              <li>Some small images have no shell. The app tells you, and you still have the logs.</li>
            </Bullets>
          </>
        ),
      },
      {
        id: 'psql',
        title: 'Look into a Postgres database',
        body: (
          <>
            <p>
              For a Postgres database there is an extra button, <B>{UI.openPsql}</B>. It opens psql, the program for asking the
              database questions.
            </p>
            <Steps>
              <li>Check the user and the name of the database. They are usually filled in correctly.</li>
              <li>Type the password if there is one. For many databases you can leave it empty.</li>
              <li>
                Keep <B>{UI.readOnly}</B> ticked if you only want to look.
              </li>
              <li>
                Press <B>{UI.openPsql}</B>.
              </li>
            </Steps>
            <PsqlFigure />
            <Table
              heads={['Type this', 'To see']}
              widths={['50%', '50%']}
              rows={[
                [<C key="c">\dt</C>, 'All tables'],
                [<C key="c">\d orders</C>, 'What the table orders looks like'],
                [<C key="c">SELECT * FROM orders LIMIT 10;</C>, 'Ten orders. Do not forget the semicolon.'],
                [<C key="c">\q</C>, 'Nothing, it closes psql'],
              ]}
            />
            <Bullets>
              <li>
                <B>Without Read only, a DELETE happens at once.</B> Nobody asks whether you are sure, and there is no undo button.
              </li>
              <li>Read only protects you from slips. It can be switched off inside psql, so it is not a lock.</li>
            </Bullets>
          </>
        ),
      },
      {
        id: 'database',
        title: 'Database client',
        body: (
          <>
            <p>
              The <B>Database</B> tab connects directly to databases running on or reachable from your server — with no
              extra agent, no open database ports, and zero telemetry. It supports{' '}
              <B>PostgreSQL, MySQL, MariaDB, SQLite, ClickHouse, Redis / Valkey, and MongoDB</B>.
            </p>
            <h3>Safety by default</h3>
            <Bullets>
              <li>
                Connections open <B>Read only</B>. Turn on Read / Write only when you intend to change data.
              </li>
              <li>
                Passwords, tunnels, and query history stay in memory only and close automatically when you disconnect.
              </li>
              <li>
                Activity history records who connected, which table, collection, or key was touched, and counts — never
                passwords, values, or query text.
              </li>
              <li>
                Risky SQL (<C>DROP</C>, <C>TRUNCATE</C>, <C>DELETE</C> or <C>UPDATE</C> without <C>WHERE</C>) warns
                first and can estimate how many rows match.
              </li>
              <li>
                Drag the edge of the schema, collections, or keys sidebar to resize it (double-click the edge to reset),
                or drag far left / press <C>Ctrl+B</C> to collapse and expand it for more table room.
              </li>
            </Bullets>
            <h3>What each engine offers</h3>
            <Table
              heads={['Engine', 'How it connects', 'Main features']}
              widths={['24%', '30%', '46%']}
              rows={[
                [
                  'PostgreSQL, MySQL, MariaDB',
                  'SSH tunnel (auto-detected container or host & port)',
                  'Collapsible schema tree (Tables, Views, Materialized views, Sequences, Functions & Triggers + Ctrl+K Quick Jump), database switcher, inline cell editing (Enter/Tab/Esc/NULL), right-click menu, Shift+Click aggregates, transposed view, column pinning/resizing, page-size & exact count button, SQL console with column autocomplete, Format SQL, multi-result tabs & quick charts, Table Designer & safe DDL preview, Find data, Schema diff, EXPLAIN with Seq Scan hints, Activity & locks, HTML/ASCII/CSV/JSON/SQL export with preview, dump download, CSV/JSON import.',
                ],
                [
                  'SQLite',
                  'Over SSH using Python sqlite3 (file path)',
                  'Read-only URI mode=ro, browse/edit/preview, DDL, ER diagram, SQL console, EXPLAIN QUERY PLAN, export, dump, import.',
                ],
                [
                  'ClickHouse',
                  'SSH tunnel (native TCP, default port 9000)',
                  'Schema/DDL browser, filter & sort, SQL console with EXPLAIN, active processes & KILL QUERY, CSV/JSON/JSONL/SQL export. Inline edits stay off for append-mostly tables.',
                ],
                [
                  'Redis / Valkey',
                  'SSH tunnel (default port 6379)',
                  'Safe cursor SCAN (never KEYS *), inspect & edit string/hash/list/set/zset, TTL editor, delete confirm, server INFO, and read-only command allowlist.',
                ],
                [
                  'MongoDB',
                  'SSH tunnel (default port 27017)',
                  'Collections & stats, JSON filter/sort/pagination (JS eval operators blocked), view/insert/edit/delete documents, indexes, Copy insertOne/insertMany, JSON/JSONL export.',
                ],
              ]}
            />
          </>
        ),
      },
      {
        id: 'files',
        title: 'Files and folders',
        body: (
          <>
            <p>
              The <B>{UI.files}</B> tab shows the server’s files like the file manager on your computer. You can read and change
              them, make new ones, and move them between your computer and the server.
            </p>
            <p>
              Example: customers of the shop cannot upload large photos, because nginx only allows 1 MB. You open{' '}
              <C>/etc/nginx/sites-available/shop.conf</C>, change the number and press <B>Save</B>. The app shows the line that
              changes and lets nginx check it. After saving it reminds you that nginx has to reload.
            </p>
            <h3>Find your way</h3>
            <Bullets>
              <li>
                Every part of the path at the top is a link. <B>Type a path</B> takes a folder or a file.
              </li>
              <li>
                <B>Go to</B> lists the folder of your project, its compose file and .env, <C>/etc</C>, <C>/var/log</C>, the folders
                you used last, and the trash.
              </li>
              <li>
                The filter looks at the names in this folder. <B>Search in all folders below</B> also looks inside the folders in it.
              </li>
            </Bullets>
            <h3>Change a file</h3>
            <Steps>
              <li>Press its name and type. “Not saved” appears next to it.</li>
              <li>
                Press <B>Save</B>. You see which lines change. For nginx, sshd, Docker, compose files, sudoers and JSON files the
                server also checks whether the file is valid.
              </li>
              <li>Confirm. Only now something is written. The version before is kept.</li>
            </Steps>
            <Bullets>
              <li>
                <B>The check finds a mistake?</B> Go back and correct it. <B>Save anyway</B> is there for the rare case that you know
                better, but not for sudoers: a mistake in it would lock everyone out of <C>sudo su</C>.
              </li>
              <li>
                <B>Someone else saved the file while you typed?</B> Nothing is overwritten. You can compare the two, and your text
                stays.
              </li>
              <li>
                <B>Older versions</B> has what was replaced by saving here, not what was changed in a terminal. For the .env of a
                project they are also in <B>{UI.history}</B>.
              </li>
              <li>
                Saving does not restart anything. A container with this file inside keeps the old text until it is restarted or
                deployed. The page says so after saving.
              </li>
              <li>Files over 1 MB show only their beginning or end, and files that are not text can only be downloaded.</li>
            </Bullets>
            <h3>Everything else</h3>
            <Table
              heads={['Button', 'What happens']}
              widths={['30%', '70%']}
              rows={[
                ['New', 'A folder, a file, or a terminal in this folder. A new file is made when you save it the first time.'],
                [
                  'Upload',
                  'Sends files from your computer, at most 2 GB each. You can also drop them on the list. If a name is taken, the app asks.',
                ],
                ['Download', 'Saves the file on your computer. A folder comes as one .tar.gz file.'],
                ['Copy to, Move to', 'They never replace something that is there already. Tick several rows to do it at once.'],
                [
                  'Permissions',
                  'Who may read, write and run it, and who owns it. For a folder this changes only the folder, not what is in it.',
                ],
                [
                  'Delete',
                  <>
                    Moves it to the trash of the server. <B>Undo</B> is offered right after. In the trash, <B>Put back</B> returns it
                    and <B>Delete for good</B> cannot be undone. The trash uses disk space until someone empties it.
                  </>,
                ],
              ]}
            />
            <Bullets>
              <li>
                <B>Some things are blocked</B>, with the reason next to them. The server needs them to start or to let you in, for
                example <C>/usr</C> or <C>/etc/ssh</C>. Files there can still be edited.
              </li>
              <li>
                <B>Passwords are visible here.</B> A file is shown exactly as it is, also .env. Mind who looks at your screen. The
                app keeps no copy, and the history only says who changed which file.
              </li>
              <li>A new file belongs to the owner of the folder it is in, so your programs can use it.</li>
            </Bullets>
          </>
        ),
      },
      {
        id: 'git',
        title: 'Git repositories',
        body: (
          <>
            <p>
              Git keeps every version of a folder with files, usually together with a remote such as GitHub or GitLab. The{' '}
              <B>{UI.git}</B> tab finds these folders, called repositories, on the server by itself.
            </p>
            <p>
              Example: a colleague changed <C>docker-compose.yml</C> of the shop on their computer and pushed it to GitHub. You
              open <B>{UI.git}</B>, see “2 commits to pull” at <C>/opt/shop</C>, press <B>Pull</B>, look at what comes, and
              confirm. Then you deploy, because a pull alone does not change what is running.
            </p>
            <h3>The words</h3>
            <Table
              heads={['Word', 'What it is']}
              widths={['24%', '76%']}
              rows={[
                ['Commit', 'One saved step: some changed files, a message, who and when.'],
                ['Branch', 'A line of commits with a name, for example main.'],
                ['Tag', 'A name for one commit, for example v1.4. Not the same as the tag of an image.'],
                ['Remote, origin', 'The copy on GitHub, GitLab or your own git server.'],
              ]}
            />
            <h3>What you can do</h3>
            <Table
              heads={['Button', 'What happens']}
              widths={['30%', '70%']}
              rows={[
                [
                  'Check for new commits',
                  'Asks the remote what is new. No file changes. The list is only as new as this last check, so its time is shown.',
                ],
                [
                  'Pull',
                  'Checks, shows the commits and files that would come, and brings exactly those when you confirm.',
                ],
                [
                  'Switch branch or tag',
                  'Puts the files of another branch or tag in the folder. On a tag nothing can be pulled until you go back to a branch.',
                ],
                [
                  'Go back',
                  'Returns to a commit this server was on before, for example the one from before the last pull. A later pull brings the newer commits again.',
                ],
                [
                  'Commit',
                  <>
                    Under <B>Changes</B>, tick the files, write what you changed and press the button. Only the ticked files are
                    in it. It stays on this server until you push.
                  </>,
                ],
                [
                  'Push',
                  'Checks, shows the commits, the files and the address, and sends them when you confirm. Never by force.',
                ],
              ]}
            />
            <Bullets>
              <li>
                <B>Changed files are never overwritten.</B> If a file on the server was changed and a pull would replace it, nothing
                happens and the page names the file. Commit it, or undo your change in the <B>{UI.files}</B> tab.
              </li>
              <li>
                <B>Both sides have new commits</B>: someone has to merge them in a terminal. The app does not do that.
              </li>
              <li>
                <B>Passwords do not belong in git.</B> A file that looks like it holds a password or key, such as <C>.env</C>, is
                marked, and you have to confirm it separately. Once it is pushed, others can read it, and deleting it later does not
                remove it from the history.
              </li>
              <li>
                <B>The app has no git login.</B> It uses the access the server already has, as the user who owns the folder. If a
                pull or push is not allowed, the page says so. Many servers have a key that may only read: then a push needs write
                access, which is set at GitHub or GitLab.
              </li>
              <li>Pull, switch and go back wait while a deploy is running on the server.</li>
              <li>
                <B>A repository is missing?</B> Press <B>Add a folder</B>. This browser remembers it for this server.
              </li>
            </Bullets>
          </>
        ),
      },
      {
        id: 'terminal',
        title: 'Terminal on the server',
        body: (
          <>
            <p>
              For everything that has no button. It is the same window you know from SSH, already logged in and in the folder of
              your project. Open <B>{UI.terminal}</B> and press <B>{UI.newTerminal}</B>.
            </p>
            <Bullets>
              <li>
                With <B>{UI.openAsRoot}</B> ticked it has done <C>sudo su</C> for you. You can then change anything, so read a
                command twice before you press Enter.
              </li>
              <li>If you reload the page, the terminal is still there.</li>
              <li>
                If you close its tab or press <B>{UI.disconnect}</B>, whatever runs in it stops. For a long job, start the command
                with <C>nohup</C>.
              </li>
              <li>You can have five terminals and log windows open at once.</li>
              <li>
                Copy with <Key>Ctrl</Key> <Key>C</Key> after selecting text, paste with <Key>Ctrl</Key> <Key>V</Key>. If nothing is
                selected, <Key>Ctrl</Key> <Key>C</Key> stops the running command.
              </li>
              <li>The app records that you opened a terminal, not what you type.</li>
            </Bullets>
          </>
        ),
      },
      {
        id: 'history',
        title: 'History',
        body: (
          <>
            <p>“Who changed something on Friday?” The answer is here. It has three pages:</p>
            <Table
              heads={['Page', 'What it answers']}
              widths={['24%', '76%']}
              rows={[
                [
                  'Deployments',
                  <>
                    Who deployed what, when, and did it work? <B>{UI.output}</B> shows the details, <B>{UI.rollBack}</B> undoes it.
                  </>,
                ],
                [
                  '.env backups',
                  <>
                    What did .env look like before? The newest 20 copies are kept. <B>{UI.restore}</B> brings the whole file back,
                    also settings that are not versions. Nothing restarts until you deploy.
                  </>,
                ],
                [
                  'Activity',
                  'Who connected, saved a tag, opened a terminal or stopped something? Only what was done through this app.',
                ],
              ]}
            />
          </>
        ),
      },
    ],
  },
  {
    title: 'Set up a server',
    sections: [
      {
        id: 'crane',
        title: 'crane, for the list of tags',
        body: (
          <>
            <p>
              Docker can fetch a version, but it cannot tell which versions exist. A small free program from Google, called crane,
              can. With it you pick a tag from a list. Without it you type the tag yourself.
            </p>
            <Table
              heads={['What', 'Without crane']}
              widths={['58%', '42%']}
              rows={[
                ['See what is running, and the statuses', 'Works'],
                ['Type a tag, with a check that it exists', 'Works'],
                ['Deploy, roll back, logs, terminals', 'Works'],
                ['Pick a tag from a list', 'Does not work'],
              ]}
            />
            <h3>Install it</h3>
            <p>
              Press <B>{UI.changeTag}</B> on any service. If crane is missing, there is a button <B>{UI.installCrane}</B>. It takes
              up to a minute and is needed once per server.
            </p>
            <p>
              It puts one file on the server, <C>/usr/local/bin/crane</C>, after checking that it is the real one. If the server
              has no internet access, the app sends its own copy. To remove it, delete that file.
            </p>
          </>
        ),
      },
      {
        id: 'registry-login',
        title: 'Log in to a registry',
        body: (
          <>
            <p>
              Private images are behind a door, and the server needs the key. You give it once per server, and Docker on that
              server remembers it.
            </p>
            <Steps>
              <li>
                Press <B>{UI.registryLogin}</B> next to the service. A terminal opens with the command already typed.
              </li>
              <li>
                Press <Key>Enter</Key>, then type the user name and password of the <em>registry</em>, not of the server. For
                Docker Hub that is your Docker Hub account.
              </li>
              <li>
                When it says Login Succeeded, go back to {UI.services} and press <B>{UI.checkAgain}</B>.
              </li>
            </Steps>
            <Shell>docker login registry.example.com</Shell>
            <Bullets>
              <li>The letters do not appear while you type a password. That is normal.</li>
              <li>This app does not save what you type. Docker keeps the login on the server.</li>
              <li>
                Better than your own password: an access token that may only read. Most registries let you create one in your
                account.
              </li>
              <li>
                Already logged in, and it still asks? You were probably logged in as yourself. It has to be done as root, which
                this button takes care of.
              </li>
              <li>With Amazon ECR and some others the login ends after some hours, and you do it again.</li>
            </Bullets>
          </>
        ),
      },
    ],
  },
  {
    title: 'Connection and safety',
    sections: [
      {
        id: 'disconnect',
        title: 'When a connection closes',
        body: (
          <>
            <p>
              <B>{UI.disconnect}</B>, at the top right, logs you out of the server at once and forgets your password. Do it when
              you are done, like locking a door.
            </p>
            <h3>If you forget</h3>
            <Table
              heads={['What happens', 'When you are logged out']}
              widths={['38%', '62%']}
              rows={[
                [
                  'You walk away',
                  <>
                    After <Minutes of="idle" /> without a click or a key. Two minutes before, the app asks: press{' '}
                    <B>{UI.stay}</B>. Watching a log without touching anything counts as walking away.
                  </>,
                ],
                [
                  'You close the browser tab',
                  <>
                    After <Minutes of="grace" />. Come back before that, and you are still connected.
                  </>,
                ],
                ['The VPN or the server drops', 'As soon as the app notices.'],
                ['An administrator disconnects you', 'At once, and the page says so.'],
                ['This app is restarted', 'At once, for everyone.'],
              ]}
            />
            <p>
              <B>A running deploy always finishes,</B> whatever happens to your connection. Terminals do not: what runs in them
              stops.
            </p>
          </>
        ),
      },
      {
        id: 'security',
        title: 'What is stored',
        body: (
          <>
            <h3>Never saved</h3>
            <Table
              heads={['What', 'What happens to it']}
              widths={['38%', '62%']}
              rows={[
                ['Your server password', 'Remembered only while you are connected, then forgotten.'],
                ['Your SSH key and its passphrase', 'Used once to log in, then forgotten. The server never gets them, only a proof that you have the key.'],
                ['Codes from your phone', 'Passed on to the server once.'],
                ['Database passwords', 'Typed into psql for you, then forgotten.'],
                ['Passwords in service files', 'Replaced by dots before the file is shown to you.'],
                [
                  'Passwords and keys in .env',
                  <>
                    On the page <B>{UI.services}</B> you only see versions, and in the output of a deploy they become ***. If you open
                    the file in the <B>{UI.files}</B> tab, you see all of it. The app does not keep it.
                  </>,
                ],
                [
                  'What is in your files',
                  <>
                    Shown to you, not kept by the app. Older versions and the trash stay on the server itself, where only root can
                    read them.
                  </>,
                ],
                ['What you type in a terminal', 'Not recorded by this app.'],
                ['Logs of your programs', 'Shown to you, not kept.'],
              ]}
            />
            <h3>Saved, so the team can look it up</h3>
            <Table
              heads={['What', 'Details']}
              widths={['38%', '62%']}
              rows={[
                ['Every connection', 'Your name, user, IP address, browser, server, from when to when. Failed logins too.'],
                ['Every deploy', 'Who, when, which versions, and whether it worked.'],
                ['Every action', 'For example a saved tag, a stopped service, a changed file (its name, not its content) or a pull.'],
                ['What the compose files say', 'The image line and the variable of each service, for the Mapping page.'],
              ]}
            />
            <h3>What is the fingerprint?</h3>
            <p>
              Every server has its own, like a person. The first time, the app shows it to you and asks whether this is the right
              server. That way nobody can put another computer in between and catch your password. To compare it, run this in a
              session on that server that you already trust. One line should be the same.
            </p>
            <Shell>{'for f in /etc/ssh/ssh_host_*_key.pub; do ssh-keygen -lf $f; done'}</Shell>
            <p>
              <B>If the app says that a fingerprint has changed, stop.</B> Usually the server was reinstalled, and someone knows
              about it. Press <B>{UI.stopConnecting}</B> and tell an administrator. Only they can accept the new fingerprint,
              because that counts for everyone. Your password or key has not been sent yet.
            </p>
            <p>
              <B>You are the administrator?</B> Find out why it changed. Sign in to the admin panel, connect to the server in the
              same browser, compare the new fingerprint, then press <B>{UI.trustNew}</B>.
            </p>
          </>
        ),
      },
      {
        id: 'troubleshooting',
        title: 'When something goes wrong',
        body: (
          <>
            <p>
              Find the message you see. Many of them have a line <B>Show server output</B> with the exact words of the server.
            </p>
            <h3>Connecting</h3>
            <Table
              heads={['Message', 'What to do']}
              widths={['40%', '60%']}
              rows={[
                [
                  'The server rejected this login.',
                  'The user name, password or code is wrong. Try the same with a normal SSH client. Do not keep guessing: after a few failures logins are paused.',
                ],
                [
                  'Logins to this server are paused after 3 failed attempts.',
                  'Wait until the time shown is over. The pause is for the whole team, because the server would otherwise block the address of this app. It is usually 10 minutes. Open connections keep working.',
                ],
                [
                  'This server does not accept password logins.',
                  <>
                    It probably only takes SSH keys. Connect again and choose <B>{UI.sshKey}</B>. <A to="keys">How that works</A>
                  </>,
                ],
                [
                  'The server did not accept this SSH key.',
                  'Check the user name first: cloud servers often have their own, like ubuntu or ec2-user. If it is right, the public half of your key is missing on the server. Send the file that ends in .pub to whoever manages it.',
                ],
                [
                  'This server does not accept SSH keys.',
                  'Connect again with your password.',
                ],
                [
                  'The passphrase does not open this key.',
                  'It is the one chosen when the key was made, not your password on the server. Nothing was sent to the server, so you can try again.',
                ],
                [
                  'This is not a private key this app can read.',
                  'Choose the whole file, without .pub at the end. If you paste it, take the BEGIN and END lines too.',
                ],
                [
                  'Your password on this server has expired.',
                  'Log in once with a normal SSH client, set a new password, then connect here again.',
                ],
                [
                  'The server closed the login while waiting for your answer.',
                  'Connect again and have the code ready before you press Connect.',
                ],
                [
                  '… does not answer on port 22.',
                  'Check the address, the port and your VPN. If you can reach the server and the app cannot, the machine that runs the app is blocked by a firewall.',
                ],
                ['The name … could not be found.', 'Check the spelling, or use the IP address.'],
                [
                  '… answered, but an SSH connection could not be set up.',
                  'The port may belong to another program, or the server is overloaded or blocks the app. Try again in a few minutes.',
                ],
                [
                  '… is not on the list of servers this app may connect to.',
                  'An administrator has to add it. This also appears as: Only servers added by an administrator can be used.',
                ],
                [
                  'An administrator has turned off access to this server.',
                  'Ask them. It is often on purpose, during maintenance.',
                ],
                [
                  '… now presents a different key.',
                  <>
                    Stop, and tell an administrator. Only they can accept it. <A to="security">About fingerprints</A>
                  </>,
                ],
                ['Type your name, so teammates know who is deploying.', 'Fill in Your name. An administrator has made it required.'],
              ]}
            />
            <h3>Becoming root</h3>
            <Table
              heads={['Message', 'What to do']}
              widths={['40%', '60%']}
              rows={[
                [
                  'sudo did not accept your password.',
                  'sudo may use another password than SSH on this server. Connect again and leave the password empty: the app then asks you for each one.',
                ],
                [
                  'Your user is not allowed to run sudo su on this server.',
                  'Ask the administrator of the server to allow it in sudoers.',
                ],
                [
                  'sudo on this server only works from a terminal.',
                  'The option requiretty is on. The administrator of the server can turn it off for your user.',
                ],
                [
                  'sudo did not accept your password or code.',
                  'Most codes work only once. Wait for the next code, then connect again. The app never tries the same one twice.',
                ],
                ['sudo is not installed on this server.', 'Log in as a user that is already root.'],
              ]}
            />
            <h3>Folder, compose file and .env</h3>
            <Table
              heads={['Message', 'What to do']}
              widths={['40%', '60%']}
              rows={[
                [
                  'There is no folder … on the server.',
                  <>
                    Press <B>{UI.change}</B> above the services and correct the path. If it comes from the settings of the
                    server, tell an administrator.
                  </>,
                ],
                [
                  'There is no compose file in …',
                  'Open the folder that holds docker-compose.yml or compose.yml, not the one above it.',
                ],
                [
                  'There is no compose file … in …',
                  <>
                    The name typed as compose file is wrong. Press <B>{UI.change}</B> and pick one from the list.
                  </>,
                ],
                [
                  'The containers of this folder have the project name …',
                  <>
                    Press the button <B>Use …</B> next to the message. A deploy under the other name would start a second copy.{' '}
                    <A to="project-name">Why</A>
                  </>,
                ],
                [
                  'This folder was last deployed under the project name …',
                  <>
                    Press the button <B>Use …</B> next to the message, unless you want to start again with empty volumes. The old
                    data, such as a database, belongs to the old name.
                  </>,
                ],
                [
                  '… uses the project name … as well',
                  'Two folders share one name and have a service with the same name. Give one of them its own project name.',
                ],
                [
                  'There is no .env file at …',
                  'Check the path. A relative path starts at the project folder.',
                ],
                [
                  'Docker Compose cannot read this project’s files.',
                  'There is a mistake in the compose file or a variable is missing. Open the server output: Compose names the line. Correct it in the Files tab.',
                ],
                [
                  'The .env file was changed by someone else. Nothing was written.',
                  'Look at the updated lines and press the button again. Your picks are still there.',
                ],
                [
                  '… cannot be changed safely in this .env file.',
                  'The line has an unusual form, or the variable is set twice. Fix it by hand in a terminal, then press Check again.',
                ],
                [
                  'Docker did not answer on this server.',
                  <>
                    Check it in a terminal with <C>systemctl status docker</C>.
                  </>,
                ],
              ]}
            />
            <h3>Tags and registry</h3>
            <Table
              heads={['Message', 'What to do']}
              widths={['40%', '60%']}
              rows={[
                [
                  '… does not exist in the registry.',
                  'Check for a typing mistake, or wait until the build that pushes this tag has finished.',
                ],
                [
                  'The registry … wants a login to read …',
                  <A key="a" to="registry-login">
                    Log in as root on that server
                  </A>,
                ],
                [
                  'The registry … could not be reached from the server.',
                  'The server asks the registry, not your computer. Check the network, proxy and DNS of the server.',
                ],
                [
                  'crane is not installed on this server, so tags cannot be listed.',
                  <>
                    <A to="crane">Install it</A>, or type the tag.
                  </>,
                ],
                [
                  'A service is missing, or its tag cannot be changed',
                  <>
                    The app can change a tag only if the compose file takes it from .env, like{' '}
                    <C>{'image: shop/api:${API_TAG}'}</C>. <A to="mapping">How tags and images are connected</A>
                  </>,
                ],
              ]}
            />
            <h3>Deploying</h3>
            <Table
              heads={['Message', 'What to do']}
              widths={['40%', '60%']}
              rows={[
                [
                  '… is deploying … on this server.',
                  'One deploy at a time. The strip at the bottom shows who and how far. Yours can start when it is finished.',
                ],
                [
                  'Pulling the images failed.',
                  'Nothing was restarted and the old tag is back in .env. Common reasons: no registry login, no space on the disk, a tag that was deleted.',
                ],
                [
                  '… is unhealthy, or keeps restarting',
                  <>
                    Read the <A to="logs">logs</A> of the service. To get back quickly, <A to="rollback">roll back</A> first and
                    look for the reason afterwards.
                  </>,
                ],
                [
                  'Unknown result',
                  'The app lost contact during the deploy. It probably finished. Connect again: the app looks up the result on the server.',
                ],
                [
                  'The server did not finish within … seconds.',
                  'The server is busy. Try again in a moment.',
                ],
              ]}
            />
            <h3>Terminals, logs and the app itself</h3>
            <Table
              heads={['Message', 'What to do']}
              widths={['40%', '60%']}
              rows={[
                [
                  'This page stopped working',
                  <>
                    A fault in this app, not on your server. Press <B>Reload</B>: you are still connected. If it comes back, send the
                    last line of that page to whoever runs the app.
                  </>,
                ],
                [
                  '5 terminals and log views are already open on this server.',
                  'Close one you do not need. Views in your other browser tabs count too.',
                ],
                ['… has no shell.', 'The image was made without one. Use its logs.'],
                ['psql is not installed in …', 'Choose the container that runs Postgres.'],
                [
                  'The connection to this server is closed.',
                  <>
                    Log in again. <A to="disconnect">Why connections close</A>
                  </>,
                ],
                ['Serverferry could not be reached.', 'Check your VPN, then reload the page.'],
                [
                  'The app cannot reach its database.',
                  'Open connections still work. If it stays, tell whoever runs this app.',
                ],
                [
                  'This request did not come from the app’s own page.',
                  'Open the app at its normal address. After moving it to a new address, ALLOWED_ORIGINS has to be changed.',
                ],
              ]}
            />
          </>
        ),
      },
      {
        id: 'shortcuts',
        title: 'Keyboard shortcuts',
        body: (
          <Table
            heads={['Where', 'Keys', 'What happens']}
            widths={['28%', '26%', '46%']}
            rows={[
              [UI.services, <Key key="k">/</Key>, 'Go to the filter. Esc clears it.'],
              [
                'Tag list',
                <>
                  <Key>↑</Key> <Key>↓</Key> <Key>Enter</Key>
                </>,
                'Move through the tags and pick one.',
              ],
              [
                UI.files,
                <>
                  <Key>Ctrl</Key> <Key>S</Key>
                </>,
                'Save the open file. You see the changes first.',
              ],
              ['Panels and dialogs', <Key key="k">Esc</Key>, 'Close without changing anything.'],
              [
                'Logs',
                <>
                  <Key>Ctrl</Key> <Key>F</Key>
                </>,
                'Search the lines shown. Enter and Shift Enter go through the matches.',
              ],
              [
                'Terminal',
                <>
                  <Key>Ctrl</Key> <Key>F</Key>
                </>,
                'Search what the terminal has shown.',
              ],
              [
                'Terminal',
                <>
                  <Key>Ctrl</Key> <Key>C</Key>
                </>,
                'Copy if text is selected, otherwise stop the running command.',
              ],
              [
                'Terminal',
                <>
                  <Key>Ctrl</Key> <Key>V</Key>
                </>,
                'Paste.',
              ],
              ['This page', <Key key="k">/</Key>, 'Search the help.'],
            ]}
          />
        ),
      },
    ],
  },
  {
    title: 'For administrators',
    sections: [
      {
        id: 'admin',
        title: 'The admin panel',
        body: (
          <>
            <p>
              <a href="/admin" className="text-link underline underline-offset-2">
                Open the admin panel
              </a>
              . It has its own login. Here you manage user accounts, see who used which server, and set things up so
              that everyone else has less to type.
            </p>
            <h3>User accounts</h3>
            <Steps>
              <li>
                Open Users and press <B>Create user</B>. Give the user an ID, an optional name, and a password (at least
                12 characters, or use <B>Generate strong password</B>).
              </li>
              <li>
                Leave <B>Ask user to change password on first login</B> ticked so the user chooses their own password
                before opening any servers.
              </li>
              <li>
                Share the user ID and password once. Serverferry does not store passwords in plain text and cannot show
                them again after you close the window.
              </li>
              <li>
                Users can change their password at any time from their <B>Profile</B>. Changing or resetting a password
                signs out other sessions of that user. Disabling or deleting a user closes their open server connections
                right away while keeping past history.
              </li>
            </Steps>
            <h3>Add a server</h3>
            <p>Example: the shop runs on 10.20.0.14, in /opt/shop.</p>
            <Steps>
              <li>
                Open Servers and press <B>Add server</B>.
              </li>
              <li>
                Address <C>10.20.0.14</C>, name <C>prod-1</C>, environment Production. Add a location if it helps, such as
                “Mumbai, rack 4”.
              </li>
              <li>
                Project folder: <C>/opt/shop</C>. The app goes there after <C>sudo su</C>, so nobody has to look for it.
              </li>
              <li>
                .env file: leave it empty if it is in that folder. Otherwise type where it is, for example{' '}
                <C>/etc/shop/production.env</C>.
              </li>
              <li>
                Compose file and default project name: leave them empty in most cases. The app then uses docker-compose.yml and
                works the name out itself. <A to="project-name">How the name is chosen</A>
              </li>
              <li>Save, then connect to it once yourself to see that the folder is right.</li>
            </Steps>
            <p>
              Turn off access to keep everyone away from a server, for example during maintenance. People who are already
              connected stay, unless you disconnect them too: the form offers it.
            </p>
            <h3>Mappings</h3>
            <p>
              The Mapping page lists every service of every project that someone has opened, with its variable and its image, just
              as the compose files say. Most of the time you only read it, to check that each tag belongs to the right image.{' '}
              <A to="mapping">What a mapping is</A>
            </p>
            <Table
              heads={['You want to', 'Do this']}
              widths={['42%', '58%']}
              rows={[
                [
                  'Look up tags somewhere else, for one project',
                  <>
                    Press <B>Use my own</B> in that row and type the other repository.
                  </>,
                ],
                [
                  'Do that for a whole server, or everywhere',
                  <>
                    Press <B>Add mapping</B> and choose what it applies to. If several fit, the closest one counts: project, then
                    server, then every server.
                  </>,
                ],
                [
                  'Go back to what the compose file says',
                  <>
                    Press <B>Use compose file</B> in that row.
                  </>,
                ],
                ['See a project that is missing', 'Connect to its server and open the Services page once.'],
              ]}
            />
            <h3>Who was on which server?</h3>
            <Bullets>
              <li>
                <B>Access</B> lists every connection and every failed login, and how each one ended. Open connections are on top,
                and you can disconnect them.
              </li>
              <li>
                <B>Activity</B> lists single actions, <B>Usage</B> adds them up per person and server.
              </li>
              <li>
                The name is what people typed themselves. The user name and the IP address are facts, although several people can
                share one IP address behind a VPN.
              </li>
              <li>
                <B>Export CSV</B> saves what you see, for example for Excel. Entries are deleted after a year, unless you change
                that under Settings. Deployments are kept.
              </li>
            </Bullets>
            <h3>Settings</h3>
            <p>
              After how many minutes people are logged out, how many wrong passwords are allowed, and whether only servers from
              your list can be used. You can also set a default project name, for example <C>shop</C>, for folders that never ran and do
              not name themselves. It is empty at first, and that is fine: the app then works the name out itself. Changes apply at
              once.
            </p>
            <h3>Forgot the admin password?</h3>
            <p>
              On the computer that runs this app, write a new <C>ADMIN_PASSWORD</C> into its .env file. Then run these two
              commands in its folder. The first one also ends all open connections.
            </p>
            <Shell>{'docker compose up -d\ndocker compose exec backend python -m app.reset_admin'}</Shell>
          </>
        ),
      },
    ],
  },
]
